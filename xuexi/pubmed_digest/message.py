"""Render one Telegram message per article, with a hard length limit."""

from __future__ import annotations

from .models import Article, Translation
from .utils import truncate_utf16, utf16_len


def _abstract_block(article: Article, translation: Translation | None) -> str:
    if translation is None:
        return "中文摘要：\n翻译失败，见原文。"
    if not translation.sections:
        return "中文摘要：\n（原文未提供摘要）"

    lines: list[str] = []
    for section in translation.sections:
        if section.label:
            lines.append(f"{section.label}：{section.text}")
        else:
            lines.append(section.text)
    return "中文摘要：\n" + "\n\n".join(lines)


def _with_link(body: str, original_url: str, limit: int) -> str:
    full = f"{body}\n\n原文：{original_url}"
    if utf16_len(full) <= limit:
        return full

    suffix = f"\n\n…（内容已截断，完整摘要见原文）\n原文：{original_url}"
    if utf16_len(suffix) > limit:
        raise ValueError("Telegram 单条消息上限连原文链接都放不下")
    available = limit - utf16_len(suffix)
    truncated = truncate_utf16(body, available).rstrip()
    return f"{truncated}{suffix}"


def build_article_message(
    *,
    article: Article,
    translation: Translation | None,
    total: int,
    limit: int,
    is_first: bool,
    max_articles: int,
) -> str:
    header = ""
    if is_first and total < max_articles:
        header = f"今日 {total} 篇\n\n"

    lines = [
        header + "中文标题：" + (translation.title_zh if translation else "翻译失败，见原文"),
        "英文标题：" + article.title,
        "期刊：" + article.journal,
        "日期：" + article.display_date,
        "DOI：" + (article.doi or "无"),
        "PMID：" + article.pmid,
        "",
        _abstract_block(article, translation),
    ]
    body = "\n".join(lines).strip()
    return _with_link(body, article.original_url, limit)
