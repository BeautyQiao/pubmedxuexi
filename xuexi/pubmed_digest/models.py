"""Small immutable value objects shared by the pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote


@dataclass(frozen=True)
class Journal:
    """A journal as configured in journals.yaml."""

    name: str
    print_issn: str
    electronic_issn: str
    enabled: bool
    priority: int
    group: str

    @property
    def issns(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.print_issn, self.electronic_issn)))

    def issn_query(self) -> str:
        parts = " OR ".join(f'"{issn}"[IS]' for issn in self.issns)
        return f"({parts})"


@dataclass(frozen=True)
class AbstractSection:
    """One <AbstractText> element, including its original Label."""

    label: str
    text: str


@dataclass(frozen=True)
class Article:
    """Metadata and abstract extracted from a PubMed efetch record."""

    pmid: str
    title: str
    journal: str
    doi: str | None
    publication_date: str
    date_kind: str
    entrez_date: str | None
    abstract_sections: tuple[AbstractSection, ...]

    @property
    def doi_url(self) -> str | None:
        if not self.doi:
            return None
        # Keep the DOI characters that are normally legal in a URL path.
        return "https://doi.org/" + quote(self.doi, safe="/:;()_,.-")

    @property
    def pubmed_url(self) -> str:
        return f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"

    @property
    def original_url(self) -> str:
        return self.doi_url or self.pubmed_url

    @property
    def display_date(self) -> str:
        suffix = {
            "online": "（在线发表）",
            "journal": "（期刊日期）",
        }.get(self.date_kind, "")
        return f"{self.publication_date}{suffix}"

    def sort_key(self) -> tuple[str, str, int]:
        return (
            self.entrez_date or "",
            self.publication_date,
            int(self.pmid) if self.pmid.isdigit() else 0,
        )


@dataclass(frozen=True)
class TranslatedSection:
    label: str
    text: str


@dataclass(frozen=True)
class Translation:
    title_zh: str
    sections: tuple[TranslatedSection, ...]


@dataclass(frozen=True)
class LastRun:
    last_run_at: str | None
    was_enabled: bool | None


@dataclass(frozen=True)
class RunSummary:
    enabled: bool
    dry_run: bool
    total: int
    sent: int
    failed: int
    resumed: bool = False
    initial_start_day: str = ""
    widened_start_day: str = ""
