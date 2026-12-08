"""Shared helpers for the unit tests."""

from __future__ import annotations

import shutil
import textwrap
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from pubmed_digest.models import AbstractSection, Article, Journal


@contextmanager
def temporary_directory() -> Iterator[Path]:
    """Create a normal directory inside the workspace for one test.

    ``tempfile.TemporaryDirectory`` creates a mode-0700 directory that the
    Windows sandbox used for development treats as unwritable; a plain
    ``mkdir`` under the repository keeps tests usable both locally and on
    GitHub Actions.
    """
    base = Path(__file__).parent / ".testwork"
    base.mkdir(exist_ok=True)
    root = base / f"case-{uuid.uuid4().hex}"
    root.mkdir()
    try:
        yield root
    finally:
        shutil.rmtree(root, ignore_errors=True)


def make_article(
    pmid: str,
    journal: str,
    *,
    title: str | None = None,
    doi: str | None = None,
    published: str = "2026-12-06",
) -> Article:
    return Article(
        pmid=pmid,
        title=title or f"Article {pmid}",
        journal=journal,
        doi=doi if doi is not None else f"10.1000/{pmid}",
        publication_date=published,
        date_kind="online",
        entrez_date=f"{published}T10:00",
        abstract_sections=(
            AbstractSection("BACKGROUND", "Background text."),
            AbstractSection("METHODS", "Methods text with IL-6 and 120 patients."),
            AbstractSection("RESULTS", "Results text with P = 0.04."),
            AbstractSection("CONCLUSIONS", "Conclusions text."),
        ),
    )


def make_journal(name: str, priority: int, *, enabled: bool = True) -> Journal:
    return Journal(
        name=name,
        print_issn="1234-5678",
        electronic_issn="8765-4321",
        enabled=enabled,
        priority=priority,
        group="Test",
    )


def write_test_project(
    root: Path,
    *,
    journals: list[tuple[str, int, bool]] | None = None,
    max_articles: int = 5,
) -> Path:
    journals = journals or [(f"Journal {i}", i, True) for i in range(1, 6)]
    groups: list[str] = []
    for name, priority, enabled in journals:
        groups.append(
            textwrap.dedent(
                f"""\
                - name: {name}
                  print_issn: "1234-5678"
                  electronic_issn: "8765-4321"
                  enabled: {'true' if enabled else 'false'}
                  priority: {priority}
                """
            )
        )
    (root / "journals.yaml").write_text(
        "groups:\n  - name: Test Group\n    journals:\n"
        + textwrap.indent("".join(groups), "      "),
        encoding="utf-8",
    )
    (root / "config.yaml").write_text(
        textwrap.dedent(
            f"""\
            timezone: Asia/Shanghai
            max_articles: {max_articles}
            initial_window_hours: 48
            max_window_days: 7
            ncbi:
              tool: test-tool
              email: test-user@hospital.org
              retmax_per_journal: 20
              min_interval_seconds: 0
              timeout_seconds: 2
              max_retries: 0
            llm:
              base_url: https://api.deepseek.com
              model: deepseek-chat
              temperature: 0.2
              max_tokens: 2000
              timeout_seconds: 5
              max_retries: 0
            telegram:
              base_url: https://api.telegram.org
              max_message_chars: 4096
              max_retries: 2
            paths:
              journals: journals.yaml
              sent_state: state/sent.json
              last_run_state: state/last_run.json
            """
        ),
        encoding="utf-8",
    )
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "sent.json").write_text(
        '{\n  "sent": {},\n  "version": 1\n}\n', encoding="utf-8"
    )
    (root / "state" / "last_run.json").write_text(
        '{\n  "last_run_at": null,\n  "was_enabled": null\n}\n', encoding="utf-8"
    )
    return root / "config.yaml"
