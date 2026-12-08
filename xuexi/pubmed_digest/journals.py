"""Load and validate the locally curated journals.yaml library."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError
from .models import Journal


_ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$")


@dataclass(frozen=True)
class JournalGroup:
    name: str
    journals: tuple[Journal, ...]


@dataclass(frozen=True)
class JournalCatalog:
    groups: tuple[JournalGroup, ...]

    @property
    def journals(self) -> tuple[Journal, ...]:
        return tuple(j for group in self.groups for j in group.journals)

    @property
    def enabled_journals(self) -> tuple[Journal, ...]:
        """Return enabled journals in deterministic round-robin order."""
        return tuple(
            sorted(
                (j for j in self.journals if j.enabled),
                key=lambda j: (j.priority, j.name.casefold()),
            )
        )


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} 必须是非空字符串")
    return value.strip()


def _issn(value: Any, where: str) -> str:
    text = _text(value, where).upper()
    if not _ISSN_RE.fullmatch(text):
        raise ConfigError(
            f"{where} 不是合法 ISSN：{text!r}；应形如 0028-4793 或 1234-567X"
        )
    return text


def load_journals(path: str | Path) -> JournalCatalog:
    journal_path = Path(path)
    if not journal_path.is_file():
        raise ConfigError(f"找不到期刊文件：{journal_path}")
    try:
        raw = yaml.safe_load(journal_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"journals.yaml 不是合法 YAML：{exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("journals.yaml 顶层必须是 YAML 映射")
    groups_raw = raw.get("groups")
    if not isinstance(groups_raw, list) or not groups_raw:
        raise ConfigError("journals.yaml 需要非空的 groups 列表")

    seen_names: set[str] = set()
    groups: list[JournalGroup] = []
    for group_index, group_raw in enumerate(groups_raw, start=1):
        where_group = f"groups[{group_index}]"
        if not isinstance(group_raw, dict):
            raise ConfigError(f"{where_group} 必须是映射")
        group_name = _text(group_raw.get("name"), f"{where_group}.name")
        journals_raw = group_raw.get("journals")
        if not isinstance(journals_raw, list) or not journals_raw:
            raise ConfigError(f"{where_group}.journals 需要非空列表")

        journals: list[Journal] = []
        for journal_index, item in enumerate(journals_raw, start=1):
            where = f"{where_group}.journals[{journal_index}]"
            if not isinstance(item, dict):
                raise ConfigError(f"{where} 必须是映射")
            name = _text(item.get("name"), f"{where}.name")
            normalized = name.casefold()
            if normalized in seen_names:
                raise ConfigError(f"期刊重复：{name!r}（{where}）")
            seen_names.add(normalized)

            enabled = item.get("enabled")
            if not isinstance(enabled, bool):
                raise ConfigError(
                    f"{where}.enabled 必须是 true/false（不要给 false 加引号）"
                )
            priority = item.get("priority")
            if isinstance(priority, bool) or not isinstance(priority, int):
                raise ConfigError(f"{where}.priority 必须是整数")

            journals.append(
                Journal(
                    name=name,
                    print_issn=_issn(item.get("print_issn"), f"{where}.print_issn"),
                    electronic_issn=_issn(
                        item.get("electronic_issn"), f"{where}.electronic_issn"
                    ),
                    enabled=enabled,
                    priority=priority,
                    group=group_name,
                )
            )
        groups.append(JournalGroup(name=group_name, journals=tuple(journals)))

    catalog = JournalCatalog(groups=tuple(groups))
    if not catalog.enabled_journals:
        raise ConfigError(
            "journals.yaml 中没有任何 enabled: true 的期刊；"
            "如果只想暂停推送，请用 PUSH_ENABLED=false，而不是关掉全部期刊"
        )
    return catalog
