from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from pubmed_digest.errors import StateError
from pubmed_digest.state import StateStore

from .helpers import temporary_directory


class StateTests(unittest.TestCase):
    def test_mark_sent_and_last_run_round_trip(self) -> None:
        with temporary_directory() as root:
            store = StateStore(root / "state" / "sent.json", root / "state" / "last_run.json")
            self.assertEqual(store.load_sent(), {})
            now = datetime(2026, 12, 7, 0, 7, tzinfo=timezone.utc)
            store.mark_sent("123", "Journal", now)
            self.assertEqual(store.sent_pmids, {"123"})

            reloaded = StateStore(store.sent_path, store.last_run_path)
            self.assertEqual(reloaded.load_sent()["123"]["journal"], "Journal")
            self.assertEqual(
                json.loads(store.sent_path.read_text(encoding="utf-8"))["version"], 1
            )

            store.write_last_run(now, False)
            last = store.read_last_run()
            self.assertFalse(last.was_enabled)
            self.assertEqual(last.last_run_at, "2026-12-07T00:07:00Z")

    def test_corrupt_sent_state_fails_loudly(self) -> None:
        with temporary_directory() as root:
            path = root / "sent.json"
            path.write_text("{not json", encoding="utf-8")
            store = StateStore(path, root / "last.json")
            with self.assertRaises(StateError):
                store.load_sent()

    def test_missing_state_is_empty(self) -> None:
        with temporary_directory() as root:
            store = StateStore(root / "sent.json", root / "last.json")
            last = store.read_last_run()
            self.assertIsNone(last.last_run_at)
            self.assertIsNone(last.was_enabled)


if __name__ == "__main__":
    unittest.main()
