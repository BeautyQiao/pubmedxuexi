from __future__ import annotations

import unittest

from pubmed_digest.select import select_round_robin

from .helpers import make_article, make_journal


class RoundRobinTests(unittest.TestCase):
    def test_priority_then_cycles_through_journals(self) -> None:
        journals = [make_journal("B", 2), make_journal("A", 1)]
        candidates = {
            "A": {f"1{i}": make_article(f"1{i}", "A", published=f"2026-12-0{i}") for i in range(1, 4)},
            "B": {f"2{i}": make_article(f"2{i}", "B", published=f"2026-12-0{i}") for i in range(1, 4)},
        }
        selected = select_round_robin(journals, candidates, set(), 5)
        self.assertEqual(
            [(a.journal, a.pmid) for a in selected],
            [("A", "13"), ("B", "23"), ("A", "12"), ("B", "22"), ("A", "11")],
        )

    def test_sent_pmids_and_cross_journal_duplicates_are_skipped(self) -> None:
        journals = [make_journal("A", 1), make_journal("B", 2)]
        candidates = {
            "A": {"1": make_article("1", "A"), "2": make_article("2", "A")},
            "B": {"1": make_article("1", "B"), "3": make_article("3", "B")},
        }
        selected = select_round_robin(journals, candidates, {"2"}, 5)
        self.assertEqual([a.pmid for a in selected], ["1", "3"])

    def test_limit_is_respected(self) -> None:
        journals = [make_journal("A", 1)]
        candidates = {"A": {str(i): make_article(str(i), "A") for i in range(1, 8)}}
        selected = select_round_robin(journals, candidates, set(), 5)
        self.assertEqual(len(selected), 5)


if __name__ == "__main__":
    unittest.main()
