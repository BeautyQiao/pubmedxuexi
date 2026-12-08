from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from pubmed_digest.errors import ConfigError, HttpError, TelegramError
from pubmed_digest.net import HttpResponse
from pubmed_digest.telegram import TelegramClient


def ok_response() -> HttpResponse:
    return HttpResponse(
        200,
        json.dumps({"ok": True, "result": {"message_id": 42}}).encode("utf-8"),
    )


def make_client(max_retries: int = 2) -> TelegramClient:
    return TelegramClient(
        base_url="https://api.telegram.org",
        bot_token="123456:test-token",
        chat_id="987654321",
        max_message_chars=4096,
        max_retries=max_retries,
        disable_web_page_preview=True,
    )


class TelegramTests(unittest.TestCase):
    def test_successful_send_returns_message_id(self) -> None:
        with patch("pubmed_digest.telegram.http_request", return_value=ok_response()) as request:
            message_id = make_client().send("hello")
        self.assertEqual(message_id, 42)
        self.assertEqual(request.call_count, 1)
        body = request.call_args.kwargs["json_body"]
        self.assertEqual(body["chat_id"], "987654321")
        self.assertEqual(body["text"], "hello")
        self.assertTrue(body["disable_web_page_preview"])

    def test_two_failures_then_success_means_three_attempts(self) -> None:
        side_effect = [
            HttpError(500, "temporary"),
            HttpError(500, "temporary"),
            ok_response(),
        ]
        with patch(
            "pubmed_digest.telegram.http_request", side_effect=side_effect
        ) as request, patch("pubmed_digest.telegram.time.sleep"):
            message_id = make_client(max_retries=2).send("hello")
        self.assertEqual(message_id, 42)
        self.assertEqual(request.call_count, 3)

    def test_all_retries_fail_and_raise(self) -> None:
        with patch(
            "pubmed_digest.telegram.http_request",
            side_effect=HttpError(500, "still down"),
        ) as request, patch("pubmed_digest.telegram.time.sleep"):
            with self.assertRaises(TelegramError):
                make_client(max_retries=2).send("hello")
        self.assertEqual(request.call_count, 3)

    def test_over_limit_is_rejected_before_network(self) -> None:
        with patch("pubmed_digest.telegram.http_request") as request:
            with self.assertRaises(TelegramError):
                make_client().send("x" * 4097)
        request.assert_not_called()

    def test_non_private_chat_id_is_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            TelegramClient(
                base_url="https://api.telegram.org",
                bot_token="123456:test-token",
                chat_id="-100123456",
                max_message_chars=4096,
                max_retries=2,
            )


if __name__ == "__main__":
    unittest.main()
