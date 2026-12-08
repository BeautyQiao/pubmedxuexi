"""Telegram Bot API delivery with two retries and a hard message limit."""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from .errors import ConfigError, HttpError, NetworkError, TelegramError
from .net import http_request
from .utils import utf16_len

LOGGER = logging.getLogger(__name__)


class TelegramClient:
    def __init__(
        self,
        *,
        base_url: str,
        bot_token: str,
        chat_id: str,
        max_message_chars: int,
        max_retries: int,
        disable_web_page_preview: bool = True,
    ):
        if not bot_token or not bot_token.strip():
            raise ConfigError("缺少 TELEGRAM_BOT_TOKEN 环境变量")
        if not chat_id or not str(chat_id).strip():
            raise ConfigError(
                "TELEGRAM_CHAT_ID 为空。请先给 bot 发消息，再用 getUpdates "
                "获取私聊的数字 chat_id"
            )
        normalized_chat = str(chat_id).strip()
        if not re.fullmatch(r"[1-9]\d*", normalized_chat):
            raise ConfigError(
                "TELEGRAM_CHAT_ID 必须是私聊的正整数 ID（不能是群组/频道的负数 ID）；"
                f"当前为 {normalized_chat!r}"
            )
        if max_message_chars < 200 or max_message_chars > 4096:
            raise ConfigError("Telegram 单条消息长度必须在 200 到 4096 之间")

        self.base_url = base_url.rstrip("/")
        self.bot_token = bot_token.strip()
        self.chat_id = normalized_chat
        self.max_message_chars = max_message_chars
        self.max_retries = max(0, int(max_retries))
        self.disable_web_page_preview = disable_web_page_preview
        self.endpoint = (
            f"{self.base_url}/bot{self.bot_token}/sendMessage"
        )

    def send(self, text: str) -> int | None:
        if utf16_len(text) > self.max_message_chars:
            raise TelegramError(
                f"消息长度 {utf16_len(text)} 超过上限 {self.max_message_chars}；"
                "应先由消息层截断"
            )

        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": self.disable_web_page_preview,
        }
        attempts = self.max_retries + 1
        last_error: Exception | None = None

        for attempt in range(attempts):
            try:
                response = http_request(
                    "POST",
                    self.endpoint,
                    json_body=payload,
                    timeout=30.0,
                    max_retries=0,
                )
                return self._parse_response(response.body)
            except (HttpError, NetworkError, TelegramError, ValueError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    break
                delay = self._retry_delay(exc, attempt)
                LOGGER.warning(
                    "Telegram 发送失败（%s），%.1f 秒后重试（第 %d/%d 次）",
                    exc,
                    delay,
                    attempt + 1,
                    attempts - 1,
                )
                time.sleep(delay)

        raise TelegramError(f"Telegram 发送失败（已重试 {self.max_retries} 次）：{last_error}")

    @staticmethod
    def _retry_delay(exc: Exception, attempt: int) -> float:
        if isinstance(exc, HttpError) and exc.retry_after is not None:
            return max(0.0, min(exc.retry_after, 60.0))
        return min(1.0 * (2**attempt), 10.0)

    @staticmethod
    def _parse_response(body: bytes) -> int | None:
        try:
            payload: Any = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TelegramError("Telegram 返回了无法解析的 JSON") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            description = (
                payload.get("description")
                if isinstance(payload, dict)
                else "未知错误"
            )
            raise TelegramError(f"Telegram API 拒绝发送：{description}")
        result = payload.get("result")
        if isinstance(result, dict):
            message_id = result.get("message_id")
            return message_id if isinstance(message_id, int) else None
        return None
