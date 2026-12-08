"""Load and validate config.yaml.

All user-editable knobs live in YAML.  Secrets are deliberately *not* read
from this file; they come from environment variables so they can live in
GitHub Actions Secrets.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from .errors import ConfigError


@dataclass(frozen=True)
class NcbiConfig:
    base_url: str
    tool: str
    email: str
    retmax_per_journal: int
    min_interval_seconds: float
    timeout_seconds: float
    max_retries: int


@dataclass(frozen=True)
class LlmConfig:
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    timeout_seconds: float
    max_retries: int


@dataclass(frozen=True)
class TelegramConfig:
    base_url: str
    max_message_chars: int
    max_retries: int
    disable_web_page_preview: bool


@dataclass(frozen=True)
class AppConfig:
    config_dir: Path
    journals_path: Path
    sent_state_path: Path
    last_run_state_path: Path
    timezone: ZoneInfo
    timezone_name: str
    max_articles: int
    initial_window_hours: int
    max_window_days: int
    ncbi: NcbiConfig
    llm: LlmConfig
    telegram: TelegramConfig

    @property
    def initial_window(self) -> timedelta:
        return timedelta(hours=self.initial_window_hours)

    @property
    def max_window(self) -> timedelta:
        return timedelta(days=self.max_window_days)


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where} 必须是 YAML 映射（key: value）")
    return value


def _get_int(
    data: dict[str, Any], key: str, default: int, where: str, minimum: int = 0
) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}.{key} 必须是整数，当前为 {value!r}")
    if value < minimum:
        raise ConfigError(f"{where}.{key} 不能小于 {minimum}，当前为 {value}")
    return value


def _get_float(
    data: dict[str, Any],
    key: str,
    default: float,
    where: str,
    minimum: float = 0.0,
) -> float:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}.{key} 必须是数字，当前为 {value!r}")
    value = float(value)
    if value < minimum:
        raise ConfigError(f"{where}.{key} 不能小于 {minimum}，当前为 {value}")
    return value


def _get_bool(
    data: dict[str, Any], key: str, default: bool, where: str
) -> bool:
    value = data.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{where}.{key} 必须是 true/false，当前为 {value!r}")
    return value


def _get_text(
    data: dict[str, Any], key: str, default: str, where: str
) -> str:
    value = data.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}.{key} 必须是非空字符串")
    return value.strip()


def _resolve_path(config_dir: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = config_dir / path
    return path.resolve()


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path).expanduser()
    if not config_path.is_absolute():
        config_path = (Path.cwd() / config_path).resolve()
    else:
        config_path = config_path.resolve()
    if not config_path.is_file():
        raise ConfigError(f"找不到配置文件：{config_path}")

    try:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"config.yaml 不是合法 YAML：{exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.yaml 顶层必须是 YAML 映射")

    config_dir = config_path.parent
    timezone_name = _get_text(raw, "timezone", "Asia/Shanghai", "根节点")
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigError(
            f"无法识别 timezone={timezone_name!r}；请使用 IANA 时区，例如 Asia/Shanghai"
        ) from exc

    max_articles = _get_int(raw, "max_articles", 5, "根节点", minimum=1)
    if max_articles > 20:
        raise ConfigError("max_articles 不建议超过 20；本项目按需求默认 5")

    initial_hours = _get_int(
        raw, "initial_window_hours", 48, "根节点", minimum=1
    )
    max_days = _get_int(raw, "max_window_days", 7, "根节点", minimum=1)
    if initial_hours > max_days * 24:
        raise ConfigError(
            "initial_window_hours 不能大于 max_window_days × 24；"
            "否则“先 48 小时再放宽到 7 天”的窗口关系不成立"
        )

    paths_raw = _mapping(raw.get("paths"), "paths")
    journals_path = _resolve_path(
        config_dir,
        _get_text(paths_raw, "journals", "journals.yaml", "paths"),
    )
    sent_path = _resolve_path(
        config_dir,
        _get_text(paths_raw, "sent_state", "state/sent.json", "paths"),
    )
    last_run_path = _resolve_path(
        config_dir,
        _get_text(
            paths_raw,
            "last_run_state",
            "state/last_run.json",
            "paths",
        ),
    )

    ncbi_raw = _mapping(raw.get("ncbi"), "ncbi")
    tool = _get_text(ncbi_raw, "tool", "pubmed-daily-digest", "ncbi")
    email_value = ncbi_raw.get("email", "")
    if not isinstance(email_value, str) or not email_value.strip():
        raise ConfigError(
            "config.yaml 的 ncbi.email 不能为空；NCBI 要求随请求提供联系邮箱"
        )
    email = email_value.strip()
    domain = email.rsplit("@", 1)[-1].lower()
    if "@" not in email or domain in {"example.com", "example.org", "example.net"}:
        raise ConfigError(
            "config.yaml 的 ncbi.email 仍是占位符或无效邮箱。"
            "请改成你的真实邮箱后重试"
        )
    ncbi = NcbiConfig(
        base_url=_get_text(
            ncbi_raw,
            "base_url",
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
            "ncbi",
        ).rstrip("/"),
        tool=tool,
        email=email,
        retmax_per_journal=_get_int(
            ncbi_raw, "retmax_per_journal", 20, "ncbi", minimum=1
        ),
        min_interval_seconds=_get_float(
            ncbi_raw, "min_interval_seconds", 0.12, "ncbi", minimum=0.0
        ),
        timeout_seconds=_get_float(
            ncbi_raw, "timeout_seconds", 30.0, "ncbi", minimum=1.0
        ),
        max_retries=_get_int(ncbi_raw, "max_retries", 4, "ncbi", minimum=0),
    )
    if ncbi.retmax_per_journal > 200:
        raise ConfigError("ncbi.retmax_per_journal 不能超过 200")
    for label, url in (("ncbi.base_url", ncbi.base_url),):
        if not url.startswith(("http://", "https://")):
            raise ConfigError(f"{label} 必须以 http:// 或 https:// 开头")

    llm_raw = _mapping(raw.get("llm"), "llm")
    llm = LlmConfig(
        base_url=_get_text(
            llm_raw, "base_url", "https://api.deepseek.com", "llm"
        ).rstrip("/"),
        model=_get_text(llm_raw, "model", "deepseek-chat", "llm"),
        temperature=_get_float(llm_raw, "temperature", 0.2, "llm", minimum=0.0),
        max_tokens=_get_int(llm_raw, "max_tokens", 3000, "llm", minimum=100),
        timeout_seconds=_get_float(
            llm_raw, "timeout_seconds", 90.0, "llm", minimum=1.0
        ),
        max_retries=_get_int(llm_raw, "max_retries", 2, "llm", minimum=0),
    )
    if llm.temperature > 2:
        raise ConfigError("llm.temperature 不能大于 2")
    if llm.max_tokens > 8192:
        raise ConfigError("llm.max_tokens 不能超过 8192")
    if not llm.base_url.startswith(("http://", "https://")):
        raise ConfigError("llm.base_url 必须以 http:// 或 https:// 开头")

    telegram_raw = _mapping(raw.get("telegram"), "telegram")
    telegram = TelegramConfig(
        base_url=_get_text(
            telegram_raw,
            "base_url",
            "https://api.telegram.org",
            "telegram",
        ).rstrip("/"),
        max_message_chars=_get_int(
            telegram_raw, "max_message_chars", 4096, "telegram", minimum=200
        ),
        max_retries=_get_int(
            telegram_raw, "max_retries", 2, "telegram", minimum=0
        ),
        disable_web_page_preview=_get_bool(
            telegram_raw,
            "disable_web_page_preview",
            True,
            "telegram",
        ),
    )
    if telegram.max_message_chars > 4096:
        raise ConfigError("telegram.max_message_chars 不能超过 Telegram 的 4096 上限")
    if not telegram.base_url.startswith(("http://", "https://")):
        raise ConfigError("telegram.base_url 必须以 http:// 或 https:// 开头")

    return AppConfig(
        config_dir=config_dir,
        journals_path=journals_path,
        sent_state_path=sent_path,
        last_run_state_path=last_run_path,
        timezone=tz,
        timezone_name=timezone_name,
        max_articles=max_articles,
        initial_window_hours=initial_hours,
        max_window_days=max_days,
        ncbi=ncbi,
        llm=llm,
        telegram=telegram,
    )
