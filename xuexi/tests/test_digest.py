from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from pubmed_digest.config import load_config
from pubmed_digest.digest import execute_digest, parse_push_enabled, run_digest
from pubmed_digest.errors import TelegramError, TranslationError
from pubmed_digest.journals import load_journals
from pubmed_digest.models import TranslatedSection, Translation
from pubmed_digest.state import StateStore

from .helpers import make_article, temporary_directory, write_test_project


class FakePubMed:
    def __init__(self, pages: dict[str, list[list]]):
        self.pages = pages
        self.counts: dict[str, int] = {}
        self.calls: list[tuple[str, object, object]] = []
        self.all = {
            article.pmid: article
            for page_list in pages.values()
            for page in page_list
            for article in page
        }

    def search(self, journal, start, end):
        self.calls.append((journal.name, start, end))
        index = self.counts.get(journal.name, 0)
        self.counts[journal.name] = index + 1
        pages = self.pages.get(journal.name, [])
        if index >= len(pages):
            return []
        return [article.pmid for article in pages[index]]

    def fetch(self, journal, pmids):
        return [self.all[pmid] for pmid in pmids if pmid in self.all]


class FakeTranslator:
    def __init__(self, fail_pmids: set[str] | None = None):
        self.fail_pmids = fail_pmids or set()

    def translate(self, article):
        if article.pmid in self.fail_pmids:
            raise TranslationError(f"bad JSON for {article.pmid}")
        return Translation(
            title_zh="中文标题 " + article.title,
            sections=tuple(
                TranslatedSection(section.label, "中文：" + section.text)
                for section in article.abstract_sections
            ),
        )


class FakeTelegram:
    def __init__(self, fail_calls: set[int] | None = None):
        self.fail_calls = fail_calls or set()
        self.calls = 0
        self.messages: list[str] = []

    def send(self, text):
        self.calls += 1
        if self.calls in self.fail_calls:
            raise TelegramError("simulated failure")
        self.messages.append(text)
        return len(self.messages)


class DigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 7, 0, 7, tzinfo=timezone.utc)

    def _project(self, root: Path, journals, max_articles: int = 5):
        config_path = write_test_project(root, journals=journals, max_articles=max_articles)
        config = load_config(config_path)
        catalog = load_journals(config.journals_path)
        store = StateStore(config.sent_state_path, config.last_run_state_path)
        return config, catalog, store

    def test_normal_run_sends_five_and_updates_both_state_files(self) -> None:
        with temporary_directory() as root:
            journals = [(f"Journal {i}", i, True) for i in range(1, 6)]
            config, catalog, store = self._project(root, journals)
            pages = {
                name: [[make_article(f"1000{i}", name)]]
                for i, (name, _, _) in enumerate(journals, start=1)
            }
            fake_telegram = FakeTelegram()
            summary = execute_digest(
                config=config,
                catalog=catalog,
                store=store,
                now=self.now,
                dry_run=False,
                pubmed=FakePubMed(pages),
                translator=FakeTranslator(),
                telegram=fake_telegram,
            )
            self.assertEqual((summary.total, summary.sent, summary.failed), (5, 5, 0))
            self.assertEqual(len(fake_telegram.messages), 5)
            state = StateStore(config.sent_state_path, config.last_run_state_path)
            self.assertEqual(len(state.load_sent()), 5)
            last = state.read_last_run()
            self.assertTrue(last.was_enabled)
            self.assertEqual(last.last_run_at, "2026-12-07T00:07:00Z")

    def test_dry_run_does_not_send_or_write_state(self) -> None:
        with temporary_directory() as root:
            journals = [(f"Journal {i}", i, True) for i in range(1, 6)]
            config, catalog, store = self._project(root, journals)
            pages = {
                name: [[make_article(f"2000{i}", name)]]
                for i, (name, _, _) in enumerate(journals, start=1)
            }
            before_sent = config.sent_state_path.read_text(encoding="utf-8")
            before_last = config.last_run_state_path.read_text(encoding="utf-8")
            fake_telegram = FakeTelegram()
            output = io.StringIO()
            with redirect_stdout(output):
                summary = execute_digest(
                    config=config,
                    catalog=catalog,
                    store=store,
                    now=self.now,
                    dry_run=True,
                    pubmed=FakePubMed(pages),
                    translator=FakeTranslator(),
                    telegram=fake_telegram,
                )
            self.assertEqual(summary.total, 5)
            self.assertEqual(summary.sent, 0)
            self.assertEqual(fake_telegram.calls, 0)
            self.assertEqual(config.sent_state_path.read_text(encoding="utf-8"), before_sent)
            self.assertEqual(config.last_run_state_path.read_text(encoding="utf-8"), before_last)
            self.assertIn("DRY RUN", output.getvalue())
            self.assertIn("中文标题", output.getvalue())

    def test_translation_failure_is_marked_and_pipeline_continues(self) -> None:
        with temporary_directory() as root:
            journals = [("Journal 1", 1, True)]
            config, catalog, store = self._project(root, journals)
            articles = [make_article(f"3000{i}", "Journal 1") for i in range(1, 6)]
            fake_telegram = FakeTelegram()
            summary = execute_digest(
                config=config,
                catalog=catalog,
                store=store,
                now=self.now,
                dry_run=False,
                pubmed=FakePubMed({"Journal 1": [articles]}),
                translator=FakeTranslator(fail_pmids={"30005"}),
                telegram=fake_telegram,
            )
            self.assertEqual(summary.sent, 5)
            self.assertIn("翻译失败，见原文", fake_telegram.messages[0])
            self.assertNotIn("翻译失败，见原文", fake_telegram.messages[1])

    def test_send_failure_is_logged_skipped_and_not_marked_sent(self) -> None:
        with temporary_directory() as root:
            journals = [("Journal 1", 1, True)]
            config, catalog, store = self._project(root, journals)
            articles = [make_article(f"4000{i}", "Journal 1") for i in range(1, 6)]
            fake_telegram = FakeTelegram(fail_calls={1})
            summary = execute_digest(
                config=config,
                catalog=catalog,
                store=store,
                now=self.now,
                dry_run=False,
                pubmed=FakePubMed({"Journal 1": [articles]}),
                translator=FakeTranslator(),
                telegram=fake_telegram,
            )
            self.assertEqual((summary.sent, summary.failed), (4, 1))
            self.assertEqual(fake_telegram.calls, 5)
            state = StateStore(config.sent_state_path, config.last_run_state_path)
            sent = state.load_sent()
            self.assertNotIn("40005", sent)
            self.assertEqual(len(sent), 4)
            self.assertTrue(state.read_last_run().was_enabled)

    def test_widens_from_48h_to_7d_when_needed(self) -> None:
        with temporary_directory() as root:
            journals = [("Journal 1", 1, True)]
            config, catalog, store = self._project(root, journals)
            articles = [make_article(f"5000{i}", "Journal 1") for i in range(1, 6)]
            fake_pubmed = FakePubMed({"Journal 1": [[], articles]})
            summary = execute_digest(
                config=config,
                catalog=catalog,
                store=store,
                now=self.now,
                dry_run=True,
                pubmed=fake_pubmed,
                translator=FakeTranslator(),
                telegram=None,
            )
            self.assertEqual(summary.total, 5)
            self.assertEqual(summary.widened_start_day, "2026-11-30")
            self.assertEqual(len(fake_pubmed.calls), 2)
            self.assertEqual(fake_pubmed.calls[0][1].isoformat(), "2026-12-05")
            self.assertEqual(fake_pubmed.calls[1][1].isoformat(), "2026-11-30")

    def test_disabled_run_needs_no_journals_or_secrets_and_writes_only_last_run(self) -> None:
        with temporary_directory() as root:
            config_path = write_test_project(root, journals=[("Journal 1", 1, True)])
            before_sent = (root / "state" / "sent.json").read_text(encoding="utf-8")
            env = {
                "PUSH_ENABLED": "false",
                "NCBI_API_KEY": "",
                "LLM_API_KEY": "",
                "TELEGRAM_BOT_TOKEN": "",
                "TELEGRAM_CHAT_ID": "",
            }
            with patch.dict(os.environ, env, clear=False):
                summary = run_digest(config_path, now=self.now)
            self.assertFalse(summary.enabled)
            self.assertEqual(
                (root / "state" / "sent.json").read_text(encoding="utf-8"), before_sent
            )
            raw = json.loads((root / "state" / "last_run.json").read_text(encoding="utf-8"))
            self.assertFalse(raw["was_enabled"])
            self.assertEqual(raw["last_run_at"], "2026-12-07T00:07:00Z")

    def test_disabled_dry_run_does_not_write_last_run(self) -> None:
        with temporary_directory() as root:
            config_path = write_test_project(root, journals=[("Journal 1", 1, True)])
            before_last = (root / "state" / "last_run.json").read_text(encoding="utf-8")
            with patch.dict(os.environ, {"PUSH_ENABLED": "false"}, clear=False):
                summary = run_digest(config_path, now=self.now, dry_run=True)
            self.assertFalse(summary.enabled)
            self.assertEqual(
                (root / "state" / "last_run.json").read_text(encoding="utf-8"), before_last
            )

    def test_parse_push_enabled(self) -> None:
        self.assertTrue(parse_push_enabled(None))
        self.assertTrue(parse_push_enabled(""))
        self.assertTrue(parse_push_enabled("true"))
        self.assertTrue(parse_push_enabled("ON"))
        self.assertFalse(parse_push_enabled("false"))
        self.assertFalse(parse_push_enabled("0"))
        with self.assertRaises(Exception):
            parse_push_enabled("maybe")


if __name__ == "__main__":
    unittest.main()
