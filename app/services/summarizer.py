"""摘要生成：规则版（确定性）+ LLM 版（OpenAI 兼容 /chat/completions），LLM 失败自动回退（DESIGN §7.7）。"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .. import config
from ..engines.base import AppSettings

logger = logging.getLogger("callscribe.summarizer")

# ---- 规则版常量（DESIGN §7.7.1，逐字遵循） ----
ACTION_TRIGGERS: tuple[str, ...] = (
    "请",
    "需要",
    "麻烦",
    "建议",
    "务必",
    "记得",
    "稍后",
    "回访",
    "安排",
    "预约",
    "确认",
    "提交",
    "发送",
    "核实",
    "办理",
    "准备",
    "留意",
)
KEYPOINT_EXTRA_TRIGGERS: tuple[str, ...] = (
    "建议",
    "需要",
    "预计",
    "显示",
    "提醒",
    "登记",
    "提交",
    "预约",
    "处理",
)
SENTENCE_DELIMITERS = set("。！？!?；;\n")
ACTION_MIN_LEN = 8
ACTION_MAX_LEN = 48
KEYPOINT_MAX_LEN = 40
KEYWORDS_TOP_N = 6
KEYPOINTS_MAX = 5
ACTION_ITEMS_MAX = 5
SUMMARY_MAX_LEN = 200

# ---- LLM 常量（DESIGN §7.7.2） ----
LLM_SYSTEM_PROMPT = (
    "你是 CallScribe 的通话摘要助手。请阅读客服通话的转写文本，只输出一个 JSON 对象，不要输出任何解释或 Markdown 代码块。"
    "JSON 必须包含且仅包含以下字段：\n"
    '{"summary": "80-160 字的中文通话概述", "key_points": ["3-5 条关键要点"], '
    '"action_items": ["0-5 条待办或承诺事项，以「责任人：事项」格式"], "keywords": ["3-6 个主题关键词"]}\n'
    "要求：只依据转写内容，不得编造；保持中文；字符串数组中每个元素为一行。"
)
LLM_TRANSCRIPT_MAX_CHARS = 12000
LLM_TIMEOUT = httpx.Timeout(30.0, connect=5.0)

# 回退原因（固定中文短句，不拼接响应体原文）
FALLBACK_TIMEOUT = "AI 摘要调用超时，已回退规则摘要"
FALLBACK_CONNECT = "AI 摘要服务连接失败，已回退规则摘要"
FALLBACK_HTTP = "AI 摘要服务返回 HTTP {status}，已回退规则摘要"
FALLBACK_FORMAT = "AI 摘要返回格式无法解析，已回退规则摘要"
FALLBACK_OTHER = "AI 摘要调用失败，已回退规则摘要"


class _LlmFallback(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------
# 规则版摘要
# ---------------------------------------------------------------------------
def split_sentences(text: str) -> list[str]:
    """按 `。！？!?；;\\n` 分句，保留句末标点，去除首尾空白与空句。"""
    sentences: list[str] = []
    buf: list[str] = []
    for ch in text or "":
        buf.append(ch)
        if ch in SENTENCE_DELIMITERS:
            piece = "".join(buf).strip()
            if piece:
                sentences.append(piece)
            buf = []
    rest = "".join(buf).strip()
    if rest:
        sentences.append(rest)
    return sentences


def _truncate_keypoint(sentence: str) -> str:
    if len(sentence) <= KEYPOINT_MAX_LEN:
        return sentence
    return sentence[:KEYPOINT_MAX_LEN] + "…"


def build_rule_summary(
    segments: list[dict[str, Any]],
    speakers: list[dict[str, Any]],
    duration_ms: int,
    audio_mode: str,
    language: str | None = None,
    fallback_reason: str | None = None,
) -> dict[str, Any]:
    """规则版摘要（DESIGN §7.7.1，确定性）。"""
    # 1. 分句：保留 (说话人名, 句子, role) 的出现顺序
    sentence_rows: list[tuple[str, str, str]] = []
    for seg in segments:
        name = str(seg.get("speaker_name") or "")
        role = str(seg.get("role") or "")
        for sentence in split_sentences(str(seg.get("text") or "")):
            sentence_rows.append((name, sentence, role))

    all_text = "".join(str(seg.get("text") or "") for seg in segments)

    # 2. 关键词
    counts: list[tuple[int, int, str]] = []
    for idx, word in enumerate(config.SUMMARY_KEYWORD_VOCAB):
        c = all_text.count(word)
        if c >= 1:
            counts.append((idx, c, word))
    counts.sort(key=lambda item: (-item[1], item[0]))
    keywords = [word for _idx, _c, word in counts[:KEYWORDS_TOP_N]]
    if not keywords:
        keywords = ["通话记录"]

    # 3. action_items
    action_items: list[str] = []
    seen_action_sentences: set[str] = set()
    for name, sentence, _role in sentence_rows:
        s = sentence.strip()
        if not (ACTION_MIN_LEN <= len(s) <= ACTION_MAX_LEN):
            continue
        if not any(trigger in s for trigger in ACTION_TRIGGERS):
            continue
        if s in seen_action_sentences:
            continue
        seen_action_sentences.add(s)
        action_items.append(f"{name}：{s}")
        if len(action_items) >= ACTION_ITEMS_MAX:
            break

    # 4. key_points
    key_points: list[str] = []
    seen_key_points: set[str] = set()
    keyword_hits = [w for w in keywords if w in config.SUMMARY_KEYWORD_VOCAB]

    def _add_key_point(sentence: str) -> None:
        candidate = _truncate_keypoint(sentence)
        if candidate in seen_key_points:
            return
        seen_key_points.add(candidate)
        key_points.append(candidate)

    for _name, sentence, role in sentence_rows:
        if len(key_points) >= KEYPOINTS_MAX:
            break
        if role not in ("agent", "speaker"):
            continue
        s = sentence.strip()
        if not s:
            continue
        if any(w in s for w in keyword_hits) or any(t in s for t in KEYPOINT_EXTRA_TRIGGERS):
            _add_key_point(s)

    if len(key_points) < 3:
        for _name, sentence, _role in sentence_rows:
            if len(key_points) >= 3:
                break
            s = sentence.strip()
            if not s:
                continue
            _add_key_point(s)

    # 5. summary 模板
    n_segments = len(segments)
    if audio_mode == "dual":
        agent_count = sum(1 for seg in segments if seg.get("speaker_id") == "spk0")
        customer_count = sum(1 for seg in segments if seg.get("speaker_id") == "spk1")
        dist = f"坐席 {agent_count} 段 / 客户 {customer_count} 段"
    else:
        dist = f"说话人 1 {n_segments} 段"

    ts = config.format_clock_ms(duration_ms)
    head = f"本次通话时长 {ts}，共 {n_segments} 段发言（{dist}）"
    if len(keywords) >= 2:
        theme = f"，内容主要围绕{keywords[0]}、{keywords[1]}等主题展开。"
    elif len(keywords) == 1:
        theme = f"，内容主要围绕{keywords[0]}展开。"
    else:  # pragma: no cover - keywords 恒非空
        theme = "。"
    if action_items:
        tail = f"识别到 {len(action_items)} 项待跟进/待办事项。"
    else:
        tail = "未识别到明确的待办事项。"
    summary_text = (head + theme + tail)[:SUMMARY_MAX_LEN]

    result: dict[str, Any] = {
        "summary": summary_text,
        "key_points": key_points,
        "action_items": action_items,
        "keywords": keywords,
        "source": "rule",
        "generated_at": config.utc_now_iso(),
    }
    if fallback_reason:
        result["fallback_reason"] = fallback_reason
    return result


# ---------------------------------------------------------------------------
# LLM 摘要
# ---------------------------------------------------------------------------
def _build_llm_user_content(
    segments: list[dict[str, Any]],
    speakers: list[dict[str, Any]],
    duration_ms: int,
) -> str:
    ts = config.format_clock_ms(duration_ms)
    names = "、".join(str(sp.get("name") or "") for sp in speakers) or "未知"
    lines: list[str] = []
    for seg in segments:
        start_ms = seg.get("start_ms")
        if start_ms is None:
            start_ms = int(round(float(seg.get("start") or 0.0) * 1000))
        lines.append(
            f"[{config.format_clock_ms(int(start_ms))}] {seg.get('speaker_name', '')}：{seg.get('text', '')}"
        )
    transcript = "\n".join(lines)
    if len(transcript) > LLM_TRANSCRIPT_MAX_CHARS:
        transcript = transcript[:LLM_TRANSCRIPT_MAX_CHARS] + "\n（后文已截断）"
    return f"通话时长：{ts}\n说话人：{names}\n转写文本：\n{transcript}"


def _strip_code_fence(content: str) -> str:
    s = content.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[A-Za-z0-9_-]*[ \t]*\r?\n?", "", s, count=1)
    if s.endswith("```"):
        s = s[:-3]
    return s.strip()


def _parse_llm_content(content: str) -> dict[str, Any]:
    """解析 LLM 输出为摘要对象；任何不合规 → _LlmFallback(FALLBACK_FORMAT)。"""
    text = _strip_code_fence(content)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise _LlmFallback(FALLBACK_FORMAT)
    try:
        obj = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        raise _LlmFallback(FALLBACK_FORMAT)
    if not isinstance(obj, dict):
        raise _LlmFallback(FALLBACK_FORMAT)

    summary_value = obj.get("summary")
    if not isinstance(summary_value, str) or not summary_value.strip():
        raise _LlmFallback(FALLBACK_FORMAT)

    def _clean_list(field_name: str, *, allow_missing: bool, limit: int) -> list[str]:
        if field_name not in obj:
            if allow_missing:
                return []
            raise _LlmFallback(FALLBACK_FORMAT)
        raw = obj[field_name]
        if not isinstance(raw, list):
            raise _LlmFallback(FALLBACK_FORMAT)
        cleaned: list[str] = []
        for item in raw:
            if isinstance(item, str):
                value = item.strip()
            elif isinstance(item, (int, float)) and not isinstance(item, bool):
                value = str(item).strip()
            else:
                raise _LlmFallback(FALLBACK_FORMAT)
            if value:
                cleaned.append(value)
        return cleaned[:limit]

    key_points = _clean_list("key_points", allow_missing=True, limit=6)
    action_items = _clean_list("action_items", allow_missing=False, limit=5)
    keywords = _clean_list("keywords", allow_missing=True, limit=8)

    return {
        "summary": summary_value.strip(),
        "key_points": key_points,
        "action_items": action_items,
        "keywords": keywords,
    }


def build_llm_summary(
    segments: list[dict[str, Any]],
    speakers: list[dict[str, Any]],
    duration_ms: int,
    settings: AppSettings,
) -> dict[str, Any]:
    """调用 OpenAI 兼容 /chat/completions；失败抛 _LlmFallback（不泄漏 Key/响应体）。"""
    url = f"{settings.llm_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": LLM_SYSTEM_PROMPT},
            {"role": "user", "content": _build_llm_user_content(segments, speakers, duration_ms)},
        ],
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(timeout=LLM_TIMEOUT) as client:
            resp = client.post(url, headers=headers, json=payload)
    except httpx.TimeoutException:
        raise _LlmFallback(FALLBACK_TIMEOUT)
    except httpx.HTTPError:
        raise _LlmFallback(FALLBACK_CONNECT)
    except Exception:
        raise _LlmFallback(FALLBACK_OTHER)

    if resp.status_code < 200 or resp.status_code >= 300:
        raise _LlmFallback(FALLBACK_HTTP.format(status=resp.status_code))
    try:
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
    except Exception:
        raise _LlmFallback(FALLBACK_FORMAT)
    if not isinstance(content, str):
        raise _LlmFallback(FALLBACK_FORMAT)

    parsed = _parse_llm_content(content)
    return {
        "summary": parsed["summary"],
        "key_points": parsed["key_points"],
        "action_items": parsed["action_items"],
        "keywords": parsed["keywords"],
        "source": "llm",
        "generated_at": config.utc_now_iso(),
        "model": settings.llm_model,
    }


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------
def summarize(
    segments: list[dict[str, Any]],
    speakers: list[dict[str, Any]],
    duration_ms: int,
    audio_mode: str,
    language: str | None,
    settings: AppSettings,
) -> dict[str, Any]:
    """按 DESIGN §7.7 生成摘要：启用且配置齐全则尝试 LLM，任何失败回退规则版（任务不失败）。"""
    use_llm = bool(settings.llm_enabled) and settings.llm_configured()
    if not use_llm:
        return build_rule_summary(segments, speakers, duration_ms, audio_mode, language)
    try:
        return build_llm_summary(segments, speakers, duration_ms, settings)
    except _LlmFallback as exc:
        logger.info("llm summary fallback: %s", exc.reason)
        return build_rule_summary(
            segments, speakers, duration_ms, audio_mode, language, fallback_reason=exc.reason
        )
    except Exception:  # pragma: no cover - 防御性
        logger.exception("llm summary unexpected error")
        return build_rule_summary(
            segments, speakers, duration_ms, audio_mode, language, fallback_reason=FALLBACK_OTHER
        )
