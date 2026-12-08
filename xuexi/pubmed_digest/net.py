"""Tiny HTTP layer with explicit retry, rate limit, and secret redaction.

Requests are deliberately made with the standard library so the project has
only one runtime dependency (PyYAML).  Each caller decides whether a response
is valid; this module only retries transport-level failures and common
transient HTTP statuses.
"""

from __future__ import annotations

import logging
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .errors import HttpError, NetworkError

LOGGER = logging.getLogger(__name__)

DEFAULT_USER_AGENT = "pubmed-daily-digest/1.0 (+https://github.com/)"
_RETRY_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


class RateLimiter:
    """Space request starts apart to stay below an API's allowed rate."""

    def __init__(self, min_interval_seconds: float):
        self.min_interval = max(0.0, float(min_interval_seconds))
        self._next_allowed = 0.0

    def wait(self) -> None:
        if self.min_interval <= 0:
            return
        now = time.monotonic()
        delay = self._next_allowed - now
        if delay > 0:
            time.sleep(delay)
            now = time.monotonic()
        self._next_allowed = max(now, self._next_allowed) + self.min_interval


def _sanitize(text: str) -> str:
    text = re.sub(r"(?i)(api_key=)[^&\s]+", r"\1***", text)
    text = re.sub(r"(?i)(bot)[^/\s]+(/sendMessage)", r"\1***\2", text)
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1***", text)
    return text


def _body_text(body: bytes, limit: int = 1200) -> str:
    text = body.decode("utf-8", errors="replace") if body else ""
    text = _sanitize(text).replace("\r", " ").replace("\n", " ")
    return text[:limit]


def _retry_after_seconds(headers: Mapping[str, str] | None) -> float | None:
    if not headers:
        return None
    raw = headers.get("Retry-After") or headers.get("retry-after")
    if not raw:
        return None
    raw = raw.strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return max(0.0, (parsed - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def http_request(
    method: str,
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    json_body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30.0,
    max_retries: int = 3,
    limiter: RateLimiter | None = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> HttpResponse:
    """Perform one HTTP request, retrying transient failures.

    ``max_retries`` is the number of retries *after* the first attempt.
    Non-retryable HTTP responses raise immediately; retryable ones eventually
    raise after the budget is spent.
    """

    if params:
        separator = "&" if "?" in url else "?"
        url = url + separator + urlencode(params, doseq=True)

    request_headers = {
        "User-Agent": user_agent,
        "Accept": "application/json, application/xml, text/xml, */*",
    }
    if headers:
        request_headers.update(headers)

    data: bytes | None = None
    if json_body is not None:
        data = json_encode(json_body).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json; charset=utf-8")

    attempts = max(0, int(max_retries)) + 1
    last_error: Exception | None = None

    for attempt in range(attempts):
        if limiter is not None:
            limiter.wait()
        try:
            request = Request(
                url,
                data=data,
                headers=request_headers,
                method=method.upper(),
            )
            with urlopen(request, timeout=timeout) as response:
                return HttpResponse(
                    status=getattr(response, "status", 200),
                    body=response.read(),
                    headers=dict(response.headers.items()),
                )
        except HTTPError as exc:
            body = exc.read()
            status = exc.code
            retry_after = _retry_after_seconds(exc.headers)
            if status not in _RETRY_STATUSES or attempt >= attempts - 1:
                raise HttpError(status, _body_text(body), retry_after) from exc
            delay = (
                retry_after
                if retry_after is not None
                else min(2**attempt, 30) + random.uniform(0.0, 0.3)
            )
            LOGGER.warning(
                "HTTP %s，%.1f 秒后重试（第 %d/%d 次重试）",
                status,
                delay,
                attempt + 1,
                attempts - 1,
            )
            time.sleep(delay)
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            last_error = exc
            if attempt >= attempts - 1:
                break
            delay = min(2**attempt, 30) + random.uniform(0.0, 0.3)
            LOGGER.warning(
                "网络错误：%s；%.1f 秒后重试（第 %d/%d 次重试）",
                _sanitize(str(exc)),
                delay,
                attempt + 1,
                attempts - 1,
            )
            time.sleep(delay)

    raise NetworkError(
        f"网络请求失败（已重试 {max_retries} 次）：{_sanitize(str(last_error or ''))}"
    )


def json_encode(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
