"""Command-line entry point."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .digest import run_digest
from .errors import DigestError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pubmed_digest",
        description=(
            "PubMed 每日精选摘要 Telegram 推送。"
            "使用官方 E-utilities 的 esearch + efetch XML，不抓取网页。"
        ),
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="配置文件路径（默认：config.yaml）",
    )
    parser.add_argument(
        "--journals",
        default=None,
        help="期刊文件路径；相对路径按 config.yaml 所在目录解析",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只抓取和翻译并打印预览；不发送、不写 sent.json、不更新 last_run.json",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="日志级别（默认 INFO）",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    try:
        summary = run_digest(
            config_path=Path(args.config),
            journals_path=args.journals,
            dry_run=args.dry_run,
        )
    except DigestError as exc:
        logging.getLogger(__name__).error("运行失败：%s", exc)
        return 1
    except KeyboardInterrupt:
        logging.getLogger(__name__).error("已中断")
        return 130
    except Exception:  # noqa: BLE001 - last-resort CLI guard
        logging.getLogger(__name__).exception("未预期的运行错误")
        return 1

    if summary.enabled and summary.total == 0 and not summary.dry_run:
        logging.getLogger(__name__).info("本次没有可发送的文章")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
