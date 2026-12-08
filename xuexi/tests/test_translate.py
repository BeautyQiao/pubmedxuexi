from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from pubmed_digest.config import LlmConfig
from pubmed_digest.errors import HttpError, NetworkError, TranslationError
from pubmed_digest.models import AbstractSection, Article
from pubmed_digest.net import HttpResponse
from pubmed_digest.translate import Translator


def make_config(max_retries: int = 0) -> LlmConfig:
    return LlmConfig(
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        temperature=0.2,
        max_tokens=1000,
        timeout_seconds=5,
        max_retries=max_retries,
    )


def make_article() -> Article:
    return Article(
        pmid="123",
        title="IL-6 in sepsis",
        journal="Test",
        doi="10.1000/x",
        publication_date="2026-12-06",
        date_kind="online",
        entrez_date="2026-12-06T00:00",
        abstract_sections=(
            AbstractSection("BACKGROUND", "IL-6 is elevated."),
            AbstractSection("CONCLUSIONS", "No conclusion change."),
        ),
    )


def response_with(content: str) -> HttpResponse:
    payload = {"choices": [{"message": {"content": content}}]}
    return HttpResponse(200, json.dumps(payload).encode("utf-8"))


class TranslatorTests(unittest.TestCase):
    def test_valid_json_is_accepted_even_with_code_fence(self) -> None:
        content = (
            "```json\n"
            + json.dumps(
                {
                    "title_zh": "脓毒症中的 IL-6",
                    "sections": [
                        {"label": "BACKGROUND", "text": "IL-6 升高。"},
                        {"label": "CONCLUSIONS", "text": "结论未改变。"},
                    ],
                },
                ensure_ascii=False,
            )
            + "\n```"
        )
        with patch("pubmed_digest.translate.http_request", return_value=response_with(content)):
            result = Translator(make_config(), "key").translate(make_article())
        self.assertEqual(result.title_zh, "脓毒症中的 IL-6")
        self.assertEqual([s.label for s in result.sections], ["BACKGROUND", "CONCLUSIONS"])

    def test_changed_label_is_rejected(self) -> None:
        content = json.dumps(
            {
                "title_zh": "标题",
                "sections": [
                    {"label": "背景", "text": "文本"},
                    {"label": "CONCLUSIONS", "text": "文本"},
                ],
            },
            ensure_ascii=False,
        )
        with patch("pubmed_digest.translate.http_request", return_value=response_with(content)):
            with self.assertRaises(TranslationError):
                Translator(make_config(), "key").translate(make_article())

    def test_timeout_is_retried(self) -> None:
        content = json.dumps(
            {
                "title_zh": "标题",
                "sections": [
                    {"label": "BACKGROUND", "text": "文本"},
                    {"label": "CONCLUSIONS", "text": "文本"},
                ],
            },
            ensure_ascii=False,
        )
        with patch(
            "pubmed_digest.translate.http_request",
            side_effect=[NetworkError("timed out"), response_with(content)],
        ) as request, patch("pubmed_digest.translate.time.sleep"):
            result = Translator(make_config(max_retries=1), "key").translate(make_article())
        self.assertEqual(result.title_zh, "标题")
        self.assertEqual(request.call_count, 2)

    def test_auth_failure_is_not_retried(self) -> None:
        with patch(
            "pubmed_digest.translate.http_request",
            side_effect=HttpError(401, "unauthorized"),
        ) as request:
            with self.assertRaises(TranslationError):
                Translator(make_config(max_retries=2), "key").translate(make_article())
        self.assertEqual(request.call_count, 1)


if __name__ == "__main__":
    unittest.main()
