"""五种导出格式渲染：TXT / SRT / Markdown / Word(.docx) / JSON（API §3.10 / DESIGN §11）。"""

from __future__ import annotations

import io
import json
import re
from typing import Any
from urllib.parse import quote

from .. import __version__, config

EXPORT_CONTENT_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "srt": "application/x-subrip; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "json": "application/json; charset=utf-8",
}

DEMO_TXT_LINE = "【演示数据】以下内容由演示引擎生成，非真实语音识别结果。"
DEMO_SRT_TEXT = "【演示数据】本字幕由演示引擎生成，非真实语音识别结果"
DEMO_MD_LINE = "> ⚠️ **演示数据**：本文件由演示引擎生成，非真实语音识别结果。"
DEMO_DOCX_TEXT = "演示数据：本文件由演示引擎生成，非真实语音识别结果。"
DEMO_JSON_NOTICE = "本文件由演示引擎生成，非真实语音识别结果"


def _one_line(text: Any) -> str:
    return str(text or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def _table_cell(value: Any) -> str:
    return _one_line(value).replace("|", "\\|")


def _segment_start_ms(seg: dict[str, Any]) -> int:
    return int(round(float(seg.get("start") or 0.0) * 1000))


def _segment_end_ms(seg: dict[str, Any]) -> int:
    return int(round(float(seg.get("end") or 0.0) * 1000))


def _segment_ts(seg: dict[str, Any]) -> str:
    return config.format_clock_ms(_segment_start_ms(seg))


def _duration_ts(detail: dict[str, Any]) -> str:
    return config.format_clock_ms(int(detail.get("duration_ms") or 0))


def _channel_label(detail: dict[str, Any]) -> str:
    channels = detail.get("channels")
    if channels is None:
        channels = len({seg.get("channel") for seg in detail.get("segments") or []}) or 0
    mode = detail.get("audio_mode")
    mode_label = "双声道" if mode == "dual" else "单声道"
    return f"{channels} 声道（{mode_label}）"


def _engine_label(engine_used: str | None, is_demo: bool) -> str:
    if is_demo or engine_used == "demo":
        return "demo（演示引擎，非真实语音识别结果）"
    if engine_used == "local":
        return "local（本地 faster-whisper）"
    if engine_used == "cloud":
        return "cloud（云端 ASR）"
    return "未知"


def _engine_label_md(engine_used: str | None, is_demo: bool) -> str:
    if is_demo or engine_used == "demo":
        return "demo（演示引擎）"
    if engine_used == "local":
        return "local（本地 faster-whisper）"
    if engine_used == "cloud":
        return "cloud（云端 ASR）"
    return "未知"


def _summary_source_label(summary: dict[str, Any] | None) -> str:
    summary = summary or {}
    if summary.get("source") == "llm":
        return "AI 摘要"
    if summary.get("fallback_reason"):
        return "规则摘要（AI 不可用已回退）"
    return "规则摘要"


# ---------------------------------------------------------------------------
# TXT
# ---------------------------------------------------------------------------
def render_txt(detail: dict[str, Any]) -> str:
    is_demo = bool(detail.get("is_demo"))
    lines: list[str] = [
        "CallScribe 通话转写记录",
        f"标题：{_one_line(detail.get('title'))}",
        f"原始文件：{_one_line(detail.get('original_filename'))}",
        f"转写时间：{detail.get('completed_at') or ''}",
        f"时长：{_duration_ts(detail)}",
        f"引擎：{_engine_label(detail.get('engine_used'), is_demo)}",
    ]
    if is_demo:
        lines.append(DEMO_TXT_LINE)
    lines.append("")
    for seg in detail.get("segments") or []:
        lines.append(f"[{_segment_ts(seg)}] {seg.get('speaker_name', '')}：{_one_line(seg.get('text'))}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# SRT
# ---------------------------------------------------------------------------
def render_srt(detail: dict[str, Any]) -> str:
    is_demo = bool(detail.get("is_demo"))
    blocks: list[str] = []
    index = 1
    if is_demo:
        blocks.append(f"1\n00:00:00,000 --> 00:00:01,000\n{DEMO_SRT_TEXT}")
        index = 2
    for seg in detail.get("segments") or []:
        time_line = (
            f"{config.format_srt_clock_ms(_segment_start_ms(seg))} --> "
            f"{config.format_srt_clock_ms(_segment_end_ms(seg))}"
        )
        blocks.append(f"{index}\n{time_line}\n{seg.get('speaker_name', '')}：{_one_line(seg.get('text'))}")
        index += 1
    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------
def render_markdown(detail: dict[str, Any]) -> str:
    is_demo = bool(detail.get("is_demo"))
    summary = detail.get("summary") or {}
    lines: list[str] = [f"# {_one_line(detail.get('title'))}", ""]
    if is_demo:
        lines.extend([DEMO_MD_LINE, ""])
    lines.extend(
        [
            "| 项目 | 内容 |",
            "|---|---|",
            f"| 原始文件 | {_table_cell(detail.get('original_filename'))} |",
            f"| 转写时间 | {detail.get('completed_at') or ''} |",
            f"| 时长 | {_duration_ts(detail)} |",
            f"| 声道 | {_channel_label(detail)} |",
            f"| 引擎 | {_engine_label_md(detail.get('engine_used'), is_demo)} |",
            f"| 摘要来源 | {_summary_source_label(summary)} |",
            "",
            "## 摘要",
            "",
            _one_line(summary.get("summary") or ""),
            "",
            "### 关键要点",
            "",
        ]
    )
    key_points = summary.get("key_points") or []
    if key_points:
        lines.extend(f"- {_one_line(point)}" for point in key_points)
    else:
        lines.append("暂无要点")
    lines.extend(["", "### 待办事项", ""])
    action_items = summary.get("action_items") or []
    if action_items:
        lines.extend(f"- [ ] {_one_line(item)}" for item in action_items)
    else:
        lines.append("未识别到明确待办事项")
    lines.extend(["", "### 关键词", ""])
    keywords = summary.get("keywords") or []
    if keywords:
        lines.append(" ".join(f"`{_one_line(word).replace('`', '')}`" for word in keywords))
    else:
        lines.append("暂无关键词")
    lines.extend(["", "## 转写全文", ""])
    segments = detail.get("segments") or []
    if segments:
        for i, seg in enumerate(segments):
            lines.append(f"**[{_segment_ts(seg)}] {seg.get('speaker_name', '')}**：{_one_line(seg.get('text'))}")
            if i != len(segments) - 1:
                lines.append("")
    else:
        lines.append("未识别到语音内容")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Word (.docx)
# ---------------------------------------------------------------------------
def render_docx(detail: dict[str, Any]) -> bytes:
    from docx import Document
    from docx.shared import RGBColor

    is_demo = bool(detail.get("is_demo"))
    summary = detail.get("summary") or {}
    doc = Document()
    doc.add_paragraph(_one_line(detail.get("title")), style="Title")
    if is_demo:
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(DEMO_DOCX_TEXT)
        run.bold = True
        run.font.color.rgb = RGBColor(0xB8, 0x65, 0x1B)

    def add_meta(label: str, value: str) -> None:
        paragraph = doc.add_paragraph()
        label_run = paragraph.add_run(f"{label}：")
        label_run.bold = True
        paragraph.add_run(value)

    add_meta("原始文件", _one_line(detail.get("original_filename")))
    add_meta("转写时间", str(detail.get("completed_at") or ""))
    add_meta("时长", _duration_ts(detail))
    add_meta("声道", _channel_label(detail))
    add_meta("引擎", _engine_label_md(detail.get("engine_used"), is_demo))
    add_meta("摘要来源", _summary_source_label(summary))

    doc.add_heading("摘要", level=1)
    doc.add_paragraph(_one_line(summary.get("summary") or ""))
    doc.add_heading("关键要点", level=2)
    key_points = summary.get("key_points") or []
    if key_points:
        for point in key_points:
            doc.add_paragraph(_one_line(point), style="List Bullet")
    else:
        doc.add_paragraph("暂无要点")
    doc.add_heading("待办事项", level=2)
    action_items = summary.get("action_items") or []
    if action_items:
        for item in action_items:
            doc.add_paragraph(_one_line(item), style="List Bullet")
    else:
        doc.add_paragraph("未识别到明确待办事项")
    doc.add_heading("关键词", level=2)
    keywords = summary.get("keywords") or []
    doc.add_paragraph("、".join(_one_line(word) for word in keywords) if keywords else "暂无关键词")
    doc.add_heading("转写全文", level=1)
    segments = detail.get("segments") or []
    if segments:
        for seg in segments:
            paragraph = doc.add_paragraph()
            paragraph.add_run(f"[{_segment_ts(seg)}] ")
            name_run = paragraph.add_run(str(seg.get("speaker_name", "")))
            name_run.bold = True
            paragraph.add_run(f"：{_one_line(seg.get('text'))}")
    else:
        doc.add_paragraph("未识别到语音内容")

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
def render_json(detail: dict[str, Any]) -> str:
    payload = {
        "schema_version": "1.0",
        "exported_at": config.utc_now_iso(),
        "app": {"name": config.APP_NAME, "version": __version__},
        "notice": DEMO_JSON_NOTICE if detail.get("is_demo") else None,
        "job": detail,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------------------
# 统一入口 / 文件名
# ---------------------------------------------------------------------------
def render(detail: dict[str, Any], fmt: str) -> bytes:
    if fmt == "txt":
        return render_txt(detail).encode("utf-8")
    if fmt == "srt":
        return render_srt(detail).encode("utf-8")
    if fmt == "md":
        return render_markdown(detail).encode("utf-8")
    if fmt == "docx":
        return render_docx(detail)
    if fmt == "json":
        return render_json(detail).encode("utf-8")
    raise ValueError(f"unsupported export format: {fmt}")


def content_type(fmt: str) -> str:
    return EXPORT_CONTENT_TYPES[fmt]


def display_slug(title: str) -> str:
    """导出文件名 slug（API §3.10）。"""
    cleaned = "".join(ch for ch in (title or "") if ord(ch) >= 32 and ord(ch) != 127)
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", cleaned)
    cleaned = cleaned.strip("_.")
    cleaned = cleaned[:60]
    return cleaned or "callscribe"


def content_disposition(detail: dict[str, Any], fmt: str) -> str:
    job_id = str(detail.get("id") or "")
    ext = fmt
    slug = display_slug(str(detail.get("title") or ""))
    asc_name = f"callscribe-{job_id[:8]}.{ext}"
    utf8_name = f"{slug}-{job_id[:8]}.{ext}"
    return f"attachment; filename=\"{asc_name}\"; filename*=UTF-8''{quote(utf8_name, safe='')}"
