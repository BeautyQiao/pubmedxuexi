"""Date, text, and Telegram-length helpers."""

from __future__ import annotations

import re
from datetime import datetime, timezone


_WHITESPACE_RE = re.compile(r"\s+")
_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def month_number(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        number = int(value)
        return number if 1 <= number <= 12 else None
    return _MONTHS.get(value.lower().rstrip("."))


def utf16_len(value: str) -> int:
    """Telegram's practical length unit, counting astral chars as two."""
    return len(value.encode("utf-16-le")) // 2


def truncate_utf16(value: str, max_units: int) -> str:
    """Truncate without splitting a surrogate pair or exceeding max_units."""
    if max_units <= 0:
        return ""
    used = 0
    chars: list[str] = []
    for char in value:
        units = 2 if ord(char) > 0xFFFF else 1
        if used + units > max_units:
            break
        chars.append(char)
        used += units
    return "".join(chars)
