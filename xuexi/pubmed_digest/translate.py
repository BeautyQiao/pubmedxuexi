"""DeepSeek (OpenAI-compatible) structured abstract translation.

One request per article, with a strict JSON schema.  The original section
labels are part of the schema and are never translated.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any

from .config import LlmConfig
from .errors import HttpError, NetworkError, TranslationError
from .models import Article, TranslatedSection, Translation
from .net import http_request

LOGGER = logging.getLogger(__name__)

_SYSTEM_PROMPT = """你是严谨的生物医学论文翻译助手。你的唯一任务是把英文标题和英文摘要逐段翻译成简体中文。
必须遵守：
1. 只翻译，不添加、不删减、不推测任何数据、样本量、统计值、剂量、单位或结论；不要写译者注。
2. 保留输入中的分段标签原样（例如 BACKGROUND、METHODS、RESULTS、CONCLUSIONS；标签可能为空）。不得翻译、改写、增加、删除、合并或重排标签。
3. 基因名、蛋白名、药物名、疾病缩写等英文术语保留原词，大小写不变；必要时在中文后用括号保留英文原词。
4. 数字、百分号、P 值、置信区间、单位等必须原样保留；不要四舍五入。
5. 输出必须是严格 JSON，不要 Markdown 代码围栏，不要任何解释。
输出 schema：
{"title_zh":"中文标题","sections":[{"label":"与输入完全一致的标签","text":"该段中文译文"}]}
sections 的数量、顺序和 label 必须与输入完全一致。"""


def _build_prompt(article: Article) -> str:
    payload = {
        "title": article.title,
        "sections": [
            {"label": section.label, "text": section.text}
            for section in article.abstract_sections
        ],
    }
    return "请翻译以下 JSON 输入：\n" + json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    )


def _extract_json_object(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise TranslationError("模型没有返回 JSON 对象")
    candidate = text[start : end + 1]
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise TranslationError(f"模型 JSON 解析失败：{exc.msg}") from exc
    if not isinstance(value, dict):
        raise TranslationError("模型返回的 JSON 顶层不是对象")
    return value


def _validate_translation(payload: dict[str, Any], article: Article) -> Translation:
    title = payload.get("title_zh")
    if not isinstance(title, str) or not title.strip():
        raise TranslationError("模型 JSON 缺少非空 title_zh")

    raw_sections = payload.get("sections")
    if not isinstance(raw_sections, list):
        raise TranslationError("模型 JSON 缺少 sections 列表")
    if len(raw_sections) != len(article.abstract_sections):
        raise TranslationError(
            "模型返回的分段数量与原文不一致："
            f"{len(raw_sections)} != {len(article.abstract_sections)}"
        )

    sections: list[TranslatedSection] = []
    for index, (raw, source) in enumerate(
        zip(raw_sections, article.abstract_sections), start=1
    ):
        if not isinstance(raw, dict):
            raise TranslationError(f"第 {index} 段不是 JSON 对象")
        label = raw.get("label")
        text = raw.get("text")
        if not isinstance(label, str) or label.strip() != source.label:
            raise TranslationError(
                f"第 {index} 段标签变了：期望 {source.label!r}，收到 {label!r}"
            )
        if not isinstance(text, str) or not text.strip():
            raise TranslationError(f"第 {index} 段译文为空")
        sections.append(TranslatedSection(label=source.label, text=text.strip()))

    return Translation(title_zh=title.strip(), sections=tuple(sections))


def _should_retry(exc: Exception) -> bool:
    if isinstance(exc, HttpError):
        return exc.status in {408, 409, 425, 429} or exc.status >= 500
    return isinstance(exc, (NetworkError, TranslationError, TimeoutError))


class Translator:
    def __init__(self, config: LlmConfig, api_key: str):
        if not api_key or not api_key.strip():
            raise TranslationError("缺少 LLM_API_KEY 环境变量")
        self.config = config
        self.api_key = api_key.strip()
        self.endpoint = config.base_url.rstrip("/") + "/chat/completions"

    def translate(self, article: Article) -> Translation:
        last_error: Exception | None = None
        attempts = max(1, self.config.max_retries + 1)
        for attempt in range(attempts):
            try:
                return self._translate_once(article)
            except Exception as exc:  # noqa: BLE001 - classified below
                last_error = exc
                if not _should_retry(exc) or attempt >= attempts - 1:
                    break
                delay = min(1.5 * (2**attempt), 10.0)
                LOGGER.warning(
                    "PMID %s 翻译失败（%s），%.1f 秒后重试（第 %d/%d 次）",
                    article.pmid,
                    exc,
                    delay,
                    attempt + 1,
                    attempts - 1,
                )
                time.sleep(delay)
        raise TranslationError(
            f"翻译失败（PMID {article.pmid}）：{last_error}"
        ) from last_error

    def _translate_once(self, article: Article) -> Translation:
        body = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": _build_prompt(article)},
            ],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "response_format": {"type": "json_object"},
            "stream": False,
        }
        response = http_request(
            "POST",
            self.endpoint,
            json_body=body,
            headers={"Authorization": f"Bearer {self.api_key}"},
            timeout=self.config.timeout_seconds,
            max_retries=0,
        )
        try:
            payload = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TranslationError("DeepSeek 响应不是合法 JSON") from exc

        if not isinstance(payload, dict):
            raise TranslationError("DeepSeek 响应格式不正确")
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            error = payload.get("error")
            raise TranslationError(f"DeepSeek 未返回 choices：{error or payload}")
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or not content.strip():
            raise TranslationError("DeepSeek 返回了空内容")
        return _validate_translation(_extract_json_object(content), article)
