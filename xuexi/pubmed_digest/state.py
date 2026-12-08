"""Persistent sent-PMID dedupe state and last-run metadata."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import StateError
from .models import LastRun


def _read_json(path: Path, *, missing: Any) -> Any:
    if not path.exists():
        return missing
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StateError(
            f"状态文件无法读取：{path}（{exc}）。请修复或从备份恢复，"
            "不要在损坏的状态上继续运行，以免重复推送"
        ) from exc


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


class StateStore:
    def __init__(self, sent_path: Path, last_run_path: Path):
        self.sent_path = sent_path
        self.last_run_path = last_run_path
        self._sent: dict[str, dict[str, Any]] | None = None

    def load_sent(self) -> dict[str, dict[str, Any]]:
        raw = _read_json(self.sent_path, missing={"version": 1, "sent": {}})
        if not isinstance(raw, dict):
            raise StateError(f"{self.sent_path} 顶层必须是 JSON 对象")
        sent = raw.get("sent", {})
        if not isinstance(sent, dict):
            raise StateError(f"{self.sent_path} 的 sent 字段必须是对象")
        records: dict[str, dict[str, Any]] = {}
        for pmid, value in sent.items():
            if not isinstance(pmid, str) or not pmid.isdigit():
                raise StateError(f"{self.sent_path} 中有非法 PMID：{pmid!r}")
            if not isinstance(value, dict):
                raise StateError(f"{self.sent_path} 中 PMID {pmid} 的记录必须是对象")
            records[pmid] = value
        self._sent = records
        return records

    @property
    def sent_pmids(self) -> set[str]:
        if self._sent is None:
            self.load_sent()
        return set((self._sent or {}).keys())

    def mark_sent(self, pmid: str, journal: str, now: datetime) -> None:
        if self._sent is None:
            self.load_sent()
        assert self._sent is not None
        self._sent[pmid] = {
            "sent_at": now.astimezone(timezone.utc)
            .isoformat(timespec="seconds")
            .replace("+00:00", "Z"),
            "journal": journal,
        }
        self._save_sent()

    def _save_sent(self) -> None:
        _atomic_write(
            self.sent_path,
            {"version": 1, "sent": self._sent or {}},
        )

    def read_last_run(self) -> LastRun:
        raw = _read_json(self.last_run_path, missing={})
        if not isinstance(raw, dict):
            raise StateError(f"{self.last_run_path} 顶层必须是 JSON 对象")
        last_run_at = raw.get("last_run_at")
        was_enabled = raw.get("was_enabled")
        if last_run_at is not None and not isinstance(last_run_at, str):
            raise StateError(f"{self.last_run_path} 的 last_run_at 必须是字符串或 null")
        if was_enabled is not None and not isinstance(was_enabled, bool):
            raise StateError(
                f"{self.last_run_path} 的 was_enabled 必须是 true/false 或 null"
            )
        return LastRun(last_run_at=last_run_at, was_enabled=was_enabled)

    def write_last_run(self, now: datetime, was_enabled: bool) -> None:
        _atomic_write(
            self.last_run_path,
            {
                "last_run_at": now.astimezone(timezone.utc)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
                "was_enabled": bool(was_enabled),
            },
        )
