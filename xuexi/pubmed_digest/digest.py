"""Orchestration for one daily digest run."""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timezone
from pathlib import Path

from .config import AppConfig, load_config
from .errors import ConfigError, TelegramError, TranslationError
from .journals import JournalCatalog, load_journals
from .message import build_article_message
from .models import Article, RunSummary
from .pubmed import PubMedClient
from .select import select_round_robin
from .state import StateStore
from .telegram import TelegramClient
from .translate import Translator
from .utils import ensure_aware, utf16_len, utc_now
from .windows import WindowPlan, build_window_plan

LOGGER = logging.getLogger(__name__)


def parse_push_enabled(raw: str | bool | None) -> bool:
    """Parse the GitHub Repository Variable, with an explicit safe default."""
    if isinstance(raw, bool):
        return raw
    if raw is None or not str(raw).strip():
        return True
    value = str(raw).strip().lower()
    if value in {"1", "true", "yes", "on", "enabled"}:
        return True
    if value in {"0", "false", "no", "off", "disabled"}:
        return False
    raise ConfigError(
        f"PUSH_ENABLED={raw!r} 无法识别；请使用 true 或 false"
    )


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"缺少环境变量 {name}；请在 GitHub Secrets 或本地环境中设置")
    return value


def _resolve_journals_path(
    config: AppConfig, journals_path: str | Path | None
) -> Path:
    if journals_path is None:
        return config.journals_path
    path = Path(journals_path).expanduser()
    if not path.is_absolute():
        path = config.config_dir / path
    return path.resolve()


def _collect_candidates(
    *,
    pubmed: PubMedClient,
    catalog: JournalCatalog,
    sent_pmids: set[str],
    start: date,
    end: date,
    candidates: dict[str, dict[str, Article]],
    fetched: dict[str, set[str]],
) -> None:
    for journal in catalog.enabled_journals:
        pmids = pubmed.search(journal, start, end)
        known = fetched.setdefault(journal.name, set())
        new_pmids = [pmid for pmid in pmids if pmid not in known]
        if not new_pmids:
            LOGGER.info("%s：本轮没有新的 PMID 需要抓取", journal.name)
            continue
        known.update(new_pmids)
        articles = pubmed.fetch(journal, new_pmids)
        bucket = candidates.setdefault(journal.name, {})
        for article in articles:
            if article.pmid in sent_pmids:
                continue
            bucket[article.pmid] = article
        LOGGER.info("%s：解析 %d 篇候选文章", journal.name, len(articles))


def execute_digest(
    *,
    config: AppConfig,
    catalog: JournalCatalog,
    store: StateStore,
    now: datetime,
    dry_run: bool,
    pubmed: PubMedClient,
    translator: Translator,
    telegram: TelegramClient | None,
) -> RunSummary:
    """Run the enabled pipeline.  Assumes PUSH_ENABLED is true."""
    now = ensure_aware(now)
    last_run = store.read_last_run()
    plan: WindowPlan = build_window_plan(
        now=now,
        tz=config.timezone,
        initial_window_hours=config.initial_window_hours,
        max_window_days=config.max_window_days,
        last_was_enabled=last_run.was_enabled,
    )
    sent_records = store.load_sent()
    sent_pmids = set(sent_records)

    if plan.resumed:
        LOGGER.info(
            "检测到上次 PUSH_ENABLED=false；本次从 %s 00:00（%s）开始，"
            "不补发关闭期间的文章",
            plan.window_start.astimezone(config.timezone).date().isoformat(),
            config.timezone_name,
        )
    LOGGER.info(
        "初始窗口：%s 至 %s（EDAT 按天粒度；48 小时重叠）",
        plan.initial_start_day.isoformat(),
        plan.end_day.isoformat(),
    )

    candidates: dict[str, dict[str, Article]] = {}
    fetched: dict[str, set[str]] = {}
    _collect_candidates(
        pubmed=pubmed,
        catalog=catalog,
        sent_pmids=sent_pmids,
        start=plan.initial_start_day,
        end=plan.end_day,
        candidates=candidates,
        fetched=fetched,
    )
    selected = select_round_robin(
        catalog.enabled_journals,
        candidates,
        sent_pmids,
        config.max_articles,
    )

    widened = False
    if (
        len(selected) < config.max_articles
        and plan.widened_start_day < plan.initial_start_day
    ):
        widened = True
        LOGGER.info(
            "初始窗口不足 %d 篇，放宽到 %s 至 %s（不早于本次 window_start）",
            config.max_articles,
            plan.widened_start_day.isoformat(),
            plan.end_day.isoformat(),
        )
        _collect_candidates(
            pubmed=pubmed,
            catalog=catalog,
            sent_pmids=sent_pmids,
            start=plan.widened_start_day,
            end=plan.end_day,
            candidates=candidates,
            fetched=fetched,
        )
        selected = select_round_robin(
            catalog.enabled_journals,
            candidates,
            sent_pmids,
            config.max_articles,
        )

    total = len(selected)
    if total < config.max_articles:
        LOGGER.info("今日 %d 篇（不足 %d 篇，按实际数量推送）", total, config.max_articles)
    else:
        LOGGER.info("今日 %d 篇", total)

    if dry_run:
        print(
            f"DRY RUN：PUSH_ENABLED=true；窗口 {plan.initial_start_day} 至 "
            f"{plan.end_day}；选中 {total} 篇；不会发送，也不会写状态文件。"
        )

    sent_ok = 0
    send_failed = 0
    if not selected:
        if dry_run:
            print("今日 0 篇（没有可推送的文章）。")
    for index, article in enumerate(selected, start=1):
        translation = None
        LOGGER.info(
            "[%d/%d] %s PMID %s：%s",
            index,
            total,
            article.journal,
            article.pmid,
            article.title[:120],
        )
        try:
            translation = translator.translate(article)
        except TranslationError as exc:
            LOGGER.error("PMID %s 翻译失败，将标注“翻译失败，见原文”：%s", article.pmid, exc)

        message = build_article_message(
            article=article,
            translation=translation,
            total=total,
            limit=config.telegram.max_message_chars,
            is_first=(index == 1),
            max_articles=config.max_articles,
        )

        if dry_run:
            print(
                f"\n===== DRY RUN 第 {index}/{total} 篇，"
                f"{utf16_len(message)} 字符 ====="
            )
            print(message)
            continue

        if telegram is None:
            raise ConfigError("非 dry-run 模式缺少 Telegram 客户端")
        try:
            telegram.send(message)
        except TelegramError as exc:
            send_failed += 1
            LOGGER.error(
                "PMID %s 推送失败，保留未发送状态，下一轮可重试：%s",
                article.pmid,
                exc,
            )
            continue
        sent_ok += 1
        store.mark_sent(article.pmid, article.journal, now)
        LOGGER.info("PMID %s 已发送并写入 sent.json", article.pmid)

    if not dry_run:
        store.write_last_run(now, True)
        LOGGER.info(
            "完成：选中 %d 篇，成功 %d 篇，发送失败 %d 篇%s",
            total,
            sent_ok,
            send_failed,
            "（窗口已放宽）" if widened else "",
        )
    else:
        LOGGER.info("DRY RUN 完成：选中 %d 篇，未发送、未写状态", total)

    return RunSummary(
        enabled=True,
        dry_run=dry_run,
        total=total,
        sent=sent_ok,
        failed=send_failed,
        resumed=plan.resumed,
        initial_start_day=plan.initial_start_day.isoformat(),
        widened_start_day=plan.widened_start_day.isoformat() if widened else "",
    )


def run_digest(
    config_path: str | Path = "config.yaml",
    journals_path: str | Path | None = None,
    dry_run: bool = False,
    *,
    now: datetime | None = None,
    push_enabled: str | bool | None = None,
) -> RunSummary:
    """Load configuration, enforce the PUSH_ENABLED switch, and run."""
    config = load_config(config_path)
    current = ensure_aware(now or utc_now())
    enabled = parse_push_enabled(
        push_enabled if push_enabled is not None else os.environ.get("PUSH_ENABLED")
    )
    store = StateStore(config.sent_state_path, config.last_run_state_path)

    if not enabled:
        if dry_run:
            LOGGER.info(
                "PUSH_ENABLED=false；dry-run 模式只显示开关状态，"
                "不抓取、不翻译、不推送、不写状态"
            )
        else:
            store.write_last_run(current, False)
            LOGGER.info(
                "PUSH_ENABLED=false；已写入 last_run_at=%s、was_enabled=false，"
                "未抓取、未翻译、未推送",
                current.astimezone(timezone.utc).isoformat(timespec="seconds"),
            )
        return RunSummary(
            enabled=False,
            dry_run=dry_run,
            total=0,
            sent=0,
            failed=0,
        )

    catalog = load_journals(_resolve_journals_path(config, journals_path))
    ncbi_key = _require_env("NCBI_API_KEY")
    llm_key = _require_env("LLM_API_KEY")

    pubmed = PubMedClient(config.ncbi, ncbi_key)
    translator = Translator(config.llm, llm_key)
    telegram: TelegramClient | None = None
    if not dry_run:
        telegram = TelegramClient(
            base_url=config.telegram.base_url,
            bot_token=_require_env("TELEGRAM_BOT_TOKEN"),
            chat_id=_require_env("TELEGRAM_CHAT_ID"),
            max_message_chars=config.telegram.max_message_chars,
            max_retries=config.telegram.max_retries,
            disable_web_page_preview=config.telegram.disable_web_page_preview,
        )

    return execute_digest(
        config=config,
        catalog=catalog,
        store=store,
        now=current,
        dry_run=dry_run,
        pubmed=pubmed,
        translator=translator,
        telegram=telegram,
    )
