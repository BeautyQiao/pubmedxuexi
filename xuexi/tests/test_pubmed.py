from __future__ import annotations

import unittest
from pathlib import Path

from pubmed_digest.models import Journal
from pubmed_digest.pubmed import parse_pubmed_xml


FIXTURE = Path(__file__).parent / "fixtures" / "pubmed_sample.xml"


class PubMedXmlTests(unittest.TestCase):
    def setUp(self) -> None:
        journal = Journal(
            name="Journal of Test Medicine",
            print_issn="1234-5678",
            electronic_issn="8765-4321",
            enabled=True,
            priority=1,
            group="Test",
        )
        self.articles = parse_pubmed_xml(FIXTURE.read_bytes(), journal)

    def test_parses_three_articles_and_does_not_scrape(self) -> None:
        self.assertEqual([a.pmid for a in self.articles], ["10000001", "10000002", "10000003"])

    def test_structured_abstract_keeps_labels_and_nested_text(self) -> None:
        article = self.articles[0]
        self.assertEqual(
            [section.label for section in article.abstract_sections],
            ["BACKGROUND", "METHODS", "RESULTS", "CONCLUSIONS"],
        )
        self.assertIn("IL6", article.abstract_sections[1].text)
        self.assertIn("SEPSIS", article.title)
        self.assertEqual(article.doi, "10.1000/test.1")
        self.assertEqual(article.publication_date, "2026-12-04")
        self.assertEqual(article.date_kind, "online")
        self.assertEqual(article.entrez_date, "2026-12-05T10:30")
        self.assertTrue(article.original_url.startswith("https://doi.org/10.1000/"))

    def test_unstructured_abstract_has_no_invented_label(self) -> None:
        article = self.articles[1]
        self.assertEqual(len(article.abstract_sections), 1)
        self.assertEqual(article.abstract_sections[0].label, "")
        self.assertIn("2 citations", article.abstract_sections[0].text)
        self.assertEqual(article.publication_date, "2026-11")
        self.assertEqual(article.doi, "10.1000/test.2")

    def test_nlm_category_is_only_a_fallback_label(self) -> None:
        article = self.articles[2]
        self.assertEqual(article.abstract_sections[0].label, "RESULTS")
        self.assertIsNone(article.doi)
        self.assertEqual(article.original_url, "https://pubmed.ncbi.nlm.nih.gov/10000003/")
        self.assertEqual(article.publication_date, "2026")


if __name__ == "__main__":
    unittest.main()
