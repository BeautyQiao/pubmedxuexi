from __future__ import annotations

import unittest

from pubmed_digest.message import build_article_message
from pubmed_digest.models import AbstractSection, Article, TranslatedSection, Translation
from pubmed_digest.utils import utf16_len

from .helpers import make_article


def translation_for(article: Article) -> Translation:
    return Translation(
        title_zh="中文标题",
        sections=tuple(
            TranslatedSection(section.label, "中文：" + section.text)
            for section in article.abstract_sections
        ),
    )


class MessageTests(unittest.TestCase):
    def test_bilingual_fields_and_doi_link(self) -> None:
        article = make_article("10000001", "Test Journal")
        message = build_article_message(
            article=article,
            translation=translation_for(article),
            total=5,
            limit=4096,
            is_first=True,
            max_articles=5,
        )
        self.assertNotIn("今日 5 篇", message)
        self.assertIn("中文标题：中文标题", message)
        self.assertIn("英文标题：Article 10000001", message)
        self.assertIn("期刊：Test Journal", message)
        self.assertIn("DOI：10.1000/10000001", message)
        self.assertIn("PMID：10000001", message)
        self.assertIn("BACKGROUND：中文：Background text.", message)
        self.assertTrue(message.endswith("原文：https://doi.org/10.1000/10000001"))

    def test_insufficient_digest_header_only_on_first_message(self) -> None:
        article = make_article("10000002", "Test Journal")
        first = build_article_message(
            article=article,
            translation=translation_for(article),
            total=3,
            limit=4096,
            is_first=True,
            max_articles=5,
        )
        second = build_article_message(
            article=article,
            translation=translation_for(article),
            total=3,
            limit=4096,
            is_first=False,
            max_articles=5,
        )
        self.assertTrue(first.startswith("今日 3 篇\n\n"))
        self.assertNotIn("今日 3 篇", second)

    def test_missing_doi_falls_back_to_pubmed_link(self) -> None:
        article = Article(
            pmid="10000003",
            title="No DOI",
            journal="Test Journal",
            doi=None,
            publication_date="2026-12-06",
            date_kind="journal",
            entrez_date="2026-12-06T00:00",
            abstract_sections=(AbstractSection("", "Abstract."),),
        )
        message = build_article_message(
            article=article,
            translation=Translation("无 DOI", (TranslatedSection("", "摘要。"),)),
            total=1,
            limit=4096,
            is_first=True,
            max_articles=5,
        )
        self.assertIn("DOI：无", message)
        self.assertTrue(message.endswith("原文：https://pubmed.ncbi.nlm.nih.gov/10000003/"))

    def test_translation_failure_marker(self) -> None:
        article = make_article("10000004", "Test Journal")
        message = build_article_message(
            article=article,
            translation=None,
            total=5,
            limit=4096,
            is_first=False,
            max_articles=5,
        )
        self.assertIn("翻译失败，见原文", message)
        self.assertIn("中文标题：翻译失败，见原文", message)

    def test_truncation_keeps_link_and_limit(self) -> None:
        article = Article(
            pmid="10000005",
            title="Long " + "x" * 1000,
            journal="Test Journal",
            doi="10.1000/long",
            publication_date="2026-12-06",
            date_kind="online",
            entrez_date="2026-12-06T00:00",
            abstract_sections=(AbstractSection("RESULTS", "很长的摘要。" * 1000),),
        )
        long_translation = Translation(
            "超长中文标题" * 200,
            (TranslatedSection("RESULTS", "中文摘要。" * 1000),),
        )
        for limit in (500, 4096):
            message = build_article_message(
                article=article,
                translation=long_translation,
                total=5,
                limit=limit,
                is_first=False,
                max_articles=5,
            )
            self.assertLessEqual(utf16_len(message), limit)
            self.assertIn("https://doi.org/10.1000/long", message)
            self.assertIn("内容已截断", message)


if __name__ == "__main__":
    unittest.main()
