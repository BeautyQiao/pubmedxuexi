"""PubMed E-utilities client: esearch + efetch XML only."""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime

from .config import NcbiConfig
from .errors import ConfigError, PubMedError
from .models import AbstractSection, Article, Journal
from .net import RateLimiter, http_request
from .utils import clean_text, month_number

LOGGER = logging.getLogger(__name__)


def _element_text(element: ET.Element | None) -> str:
    if element is None:
        return ""
    parts: list[str] = [element.text or ""]
    for child in element:
        parts.append(_element_text(child))
        parts.append(child.tail or "")
    return clean_text("".join(parts))


def _first_text(parent: ET.Element | None, path: str) -> str:
    if parent is None:
        return ""
    return _element_text(parent.find(path))


def _node_datetime(node: ET.Element | None) -> datetime | None:
    if node is None:
        return None
    year_text = _first_text(node, "Year")
    if not year_text.isdigit():
        return None
    year = int(year_text)
    month = month_number(_first_text(node, "Month")) or 1
    day_text = _first_text(node, "Day")
    day = int(day_text) if day_text.isdigit() else 1
    hour_text = _first_text(node, "Hour")
    minute_text = _first_text(node, "Minute")
    hour = int(hour_text) if hour_text.isdigit() else 0
    minute = int(minute_text) if minute_text.isdigit() else 0
    try:
        return datetime(year, month, day, hour, minute)
    except ValueError:
        # PubMed occasionally has a partial/invalid date; keep the year-month
        # rather than dropping the record entirely.
        try:
            return datetime(year, month, 1, hour, minute)
        except ValueError:
            return None


def _format_pubdate(node: ET.Element | None) -> str:
    if node is None:
        return ""
    year = _first_text(node, "Year")
    month_text = _first_text(node, "Month")
    day_text = _first_text(node, "Day")
    if year.isdigit():
        month = month_number(month_text)
        day = int(day_text) if day_text.isdigit() else None
        if month and day:
            return f"{int(year):04d}-{month:02d}-{day:02d}"
        if month:
            return f"{int(year):04d}-{month:02d}"
        return f"{int(year):04d}"

    medline = _first_text(node, "MedlineDate")
    if medline:
        match = re.search(r"(?P<year>\d{4})(?:\s+(?P<month>[A-Za-z]{3,9}))?", medline)
        if match:
            result = match.group("year")
            month = month_number(match.group("month"))
            if month:
                result += f"-{month:02d}"
            return result
    return ""


def _extract_doi(article_node: ET.Element) -> str | None:
    for article_id in article_node.findall("./PubmedData/ArticleIdList/ArticleId"):
        if (article_id.get("IdType") or "").lower() == "doi":
            doi = clean_text(article_id.text)
            if doi:
                return doi
    for location in article_node.findall("./MedlineCitation/Article/ELocationID"):
        if (location.get("EIdType") or "").lower() == "doi":
            doi = clean_text(location.text)
            if doi:
                return doi
    return None


def _extract_sections(article_node: ET.Element) -> tuple[AbstractSection, ...]:
    sections: list[AbstractSection] = []
    for node in article_node.findall(
        "./MedlineCitation/Article/Abstract/AbstractText"
    ):
        label = clean_text(node.get("Label"))
        if not label:
            category = clean_text(node.get("NlmCategory"))
            if category and category.upper() != "UNASSIGNED":
                label = category
        text = _element_text(node)
        if text:
            sections.append(AbstractSection(label=label, text=text))
    return tuple(sections)


def _parse_record(article_node: ET.Element, journal: Journal) -> Article | None:
    pmid = _first_text(article_node, "./MedlineCitation/PMID")
    if not pmid:
        return None
    title = _first_text(article_node, "./MedlineCitation/Article/ArticleTitle")
    if not title:
        title = f"PMID {pmid}"

    article_date_node = article_node.find("./MedlineCitation/Article/ArticleDate")
    journal_date_node = article_node.find(
        "./MedlineCitation/Article/Journal/JournalIssue/PubDate"
    )
    entrez_node = article_node.find(
        "./PubmedData/History/PubMedPubDate[@PubStatus='entrez']"
    )

    entrez_dt = _node_datetime(entrez_node)
    entrez_iso = entrez_dt.strftime("%Y-%m-%dT%H:%M") if entrez_dt else None

    if article_date_node is not None:
        publication_date = _format_pubdate(article_date_node)
        date_kind = "online"
    else:
        publication_date = _format_pubdate(journal_date_node)
        date_kind = "journal" if publication_date else "pubmed"
    if not publication_date and entrez_dt is not None:
        publication_date = entrez_dt.strftime("%Y-%m-%d")
        date_kind = "pubmed"
    if not publication_date:
        publication_date = "未知"
        date_kind = "unknown"

    return Article(
        pmid=pmid,
        title=title,
        journal=journal.name,
        doi=_extract_doi(article_node),
        publication_date=publication_date,
        date_kind=date_kind,
        entrez_date=entrez_iso,
        abstract_sections=_extract_sections(article_node),
    )


def parse_pubmed_xml(xml_bytes: bytes, journal: Journal) -> list[Article]:
    """Parse an efetch PubmedArticleSet response."""
    if not xml_bytes.strip():
        raise PubMedError("PubMed efetch 返回了空 XML")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise PubMedError(f"PubMed efetch XML 解析失败：{exc}") from exc

    if root.tag == "ERROR":
        raise PubMedError(f"PubMed efetch 返回错误：{_element_text(root)}")

    articles: list[Article] = []
    for node in root.findall(".//PubmedArticle"):
        try:
            article = _parse_record(node, journal)
        except (ValueError, TypeError) as exc:
            LOGGER.warning("跳过一条无法解析的 PubMed 记录：%s", exc)
            continue
        if article is not None:
            articles.append(article)
    return articles


class PubMedClient:
    """Minimal client for the two allowed E-utilities endpoints."""

    def __init__(
        self,
        config: NcbiConfig,
        api_key: str,
        limiter: RateLimiter | None = None,
    ):
        if not api_key or not api_key.strip():
            raise ConfigError("缺少 NCBI_API_KEY 环境变量")
        self.config = config
        self.api_key = api_key.strip()
        self.limiter = limiter or RateLimiter(config.min_interval_seconds)

    def _params(self, **extra: object) -> dict[str, object]:
        params: dict[str, object] = {
            "db": "pubmed",
            "tool": self.config.tool,
            "email": self.config.email,
            "api_key": self.api_key,
        }
        params.update(extra)
        return params

    def search(self, journal: Journal, start: date, end: date) -> list[str]:
        term = (
            f"{journal.issn_query()} AND "
            f"{start.strftime('%Y/%m/%d')}:{end.strftime('%Y/%m/%d')}[EDAT] "
            f"AND hasabstract[text]"
        )
        params = self._params(
            term=term,
            retmode="json",
            retmax=self.config.retmax_per_journal,
            sort="pub date",
        )
        response = http_request(
            "GET",
            f"{self.config.base_url}/esearch.fcgi",
            params=params,
            timeout=self.config.timeout_seconds,
            max_retries=self.config.max_retries,
            limiter=self.limiter,
        )
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PubMedError("PubMed esearch 返回了无法解析的 JSON") from exc

        result = payload.get("esearchresult")
        if not isinstance(result, dict):
            raise PubMedError("PubMed esearch 响应缺少 esearchresult")
        errors = result.get("errorlist")
        if errors:
            raise PubMedError(f"PubMed esearch 返回错误：{errors}")
        id_list = result.get("idlist") or []
        if not isinstance(id_list, list):
            raise PubMedError("PubMed esearch 的 idlist 格式不正确")
        pmids = [str(item) for item in id_list if str(item).isdigit()]
        LOGGER.info(
            "%s：命中 %s 篇（窗口 %s 至 %s），取前 %d 个 PMID",
            journal.name,
            result.get("count", "?"),
            start.isoformat(),
            end.isoformat(),
            len(pmids),
        )
        return pmids

    def fetch(self, journal: Journal, pmids: list[str]) -> list[Article]:
        if not pmids:
            return []
        params = self._params(
            id=",".join(pmids),
            retmode="xml",
        )
        response = http_request(
            "GET",
            f"{self.config.base_url}/efetch.fcgi",
            params=params,
            timeout=self.config.timeout_seconds,
            max_retries=self.config.max_retries,
            limiter=self.limiter,
        )
        return parse_pubmed_xml(response.body, journal)
