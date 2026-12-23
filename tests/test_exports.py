"""导出契约测试：TXT / SRT / Markdown / DOCX / JSON（API.md §3.10，DESIGN.md §11）。"""

from __future__ import annotations

import io
import json
import re
from urllib.parse import unquote

import pytest
from docx import Document

from cs_helpers import (
    CORRUPT_WAV,
    DEMO_DOCX_TEXT,
    DEMO_JSON_NOTICE,
    DEMO_MD_LINE,
    DEMO_SRT_TEXT,
    DEMO_TXT_LINE,
    EXPORT_CONTENT_TYPES,
    ISO_Z_RE,
    SRT_TIME_LINE_RE,
    assert_error,
    assert_iso_z,
    display_slug,
    expected_content_disposition,
    expected_srt_ts,
    expected_txt_ts,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)

FORMATS = ["txt", "srt", "md", "docx", "json"]
DISPOSITION_RE = re.compile(
    r'^attachment; filename="callscribe-(?P<id8>[0-9a-f]{8})\.(?P<ext>txt|srt|md|docx|json)"; '
    r"filename\*=UTF-8''(?P<utf8>[^;]+)$"
)


def _export(client, job_id, fmt):
    return client.get(f"/api/jobs/{job_id}/export", params={"format": fmt})


def _demo_detail(client, seconds=15.0, audio_mode="dual", title="客服通话 2026/12/23"):
    filename = "export_source.wav"
    wav = synth_wav(seconds, 2 if audio_mode == "dual" else 1, 16000)
    _created, detail = upload_and_wait(client, wav, filename, title=title)
    assert detail["status"] == "completed", f"前置任务应完成：{detail.get('error_code')}"
    return detail


# ---------------------------------------------------------------------------
# 期望内容（完全按 API §3.10 文本规范独立生成）
# ---------------------------------------------------------------------------
def _expected_txt(detail):
    lines = [
        "CallScribe 通话转写记录",
        f"标题：{detail['title']}",
        f"原始文件：{detail['original_filename']}",
        f"转写时间：{detail['completed_at']}",
        f"时长：{expected_txt_ts(detail['duration_ms'] / 1000.0)}",
    ]
    if detail["is_demo"]:
        lines.append("引擎：demo（演示引擎，非真实语音识别结果）")
        lines.append(DEMO_TXT_LINE)
    elif detail["engine_used"] == "local":
        lines.append("引擎：local（本地 faster-whisper）")
    elif detail["engine_used"] == "cloud":
        lines.append("引擎：cloud（云端 ASR）")
    else:
        raise AssertionError(f"未知引擎：{detail['engine_used']}")
    lines.append("")
    for seg in detail["segments"]:
        lines.append(f"[{expected_txt_ts(seg['start'])}] {seg['speaker_name']}：{seg['text']}")
    return "\n".join(lines) + "\n"


def _expected_srt(detail):
    blocks = []
    index = 1
    if detail["is_demo"]:
        blocks.append(f"1\n00:00:00,000 --> 00:00:01,000\n{DEMO_SRT_TEXT}")
        index = 2
    for seg in detail["segments"]:
        time_line = f"{expected_srt_ts(seg['start'])} --> {expected_srt_ts(seg['end'])}"
        blocks.append(f"{index}\n{time_line}\n{seg['speaker_name']}：{seg['text']}")
        index += 1
    return "\n\n".join(blocks) + "\n"


def _summary_source_label(summary):
    if summary.get("source") == "llm":
        return "AI 摘要"
    if summary.get("fallback_reason"):
        return "规则摘要（AI 不可用已回退）"
    return "规则摘要"


def _channel_label(detail):
    return f"{detail['channels']} 声道（{'双声道' if detail['audio_mode'] == 'dual' else '单声道'}）"


def _engine_label_md(detail):
    if detail["engine_used"] == "demo":
        return "demo（演示引擎）"
    if detail["engine_used"] == "local":
        return "local（本地 faster-whisper）"
    if detail["engine_used"] == "cloud":
        return "cloud（云端 ASR）"
    return "未知"


def _expected_md(detail):
    summary = detail["summary"]
    lines = [f"# {detail['title']}", ""]
    if detail["is_demo"]:
        lines.extend([DEMO_MD_LINE, ""])
    lines.extend(
        [
            "| 项目 | 内容 |",
            "|---|---|",
            f"| 原始文件 | {detail['original_filename']} |",
            f"| 转写时间 | {detail['completed_at']} |",
            f"| 时长 | {expected_txt_ts(detail['duration_ms'] / 1000.0)} |",
            f"| 声道 | {_channel_label(detail)} |",
            f"| 引擎 | {_engine_label_md(detail)} |",
            f"| 摘要来源 | {_summary_source_label(summary)} |",
            "",
            "## 摘要",
            "",
            summary["summary"],
            "",
            "### 关键要点",
            "",
        ]
    )
    if summary["key_points"]:
        lines.extend(f"- {kp}" for kp in summary["key_points"])
    else:
        lines.append("暂无要点")
    lines.extend(["", "### 待办事项", ""])
    if summary["action_items"]:
        lines.extend(f"- [ ] {item}" for item in summary["action_items"])
    else:
        lines.append("未识别到明确待办事项")
    lines.extend(["", "### 关键词", ""])
    if summary["keywords"]:
        lines.append(" ".join(f"`{kw}`" for kw in summary["keywords"]))
    else:
        lines.append("暂无关键词")
    lines.extend(["", "## 转写全文", ""])
    for i, seg in enumerate(detail["segments"]):
        lines.append(f"**[{expected_txt_ts(seg['start'])}] {seg['speaker_name']}**：{seg['text']}")
        if i != len(detail["segments"]) - 1:
            lines.append("")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 响应头 / 文件名
# ---------------------------------------------------------------------------
def test_export_headers_and_disposition_all_formats(client):
    title = "客服通话 2026/12/23"
    detail = _demo_detail(client, seconds=9.0, title=title)
    job_id = detail["id"]
    assert detail["title"] == title
    assert display_slug(title) == "客服通话_2026_12_23"

    for fmt in FORMATS:
        resp = _export(client, job_id, fmt)
        assert resp.status_code == 200, f"{fmt}: {resp.status_code} {resp.text[:200]}"
        assert resp.headers["content-type"].lower() == EXPORT_CONTENT_TYPES[fmt].lower(), (
            f"{fmt} Content-Type 不符：{resp.headers['content-type']!r}"
        )
        assert resp.headers.get("cache-control") == "no-store"
        assert int(resp.headers["content-length"]) == len(resp.content)
        disposition = resp.headers["content-disposition"]
        assert disposition == expected_content_disposition(job_id, title, fmt), (
            f"{fmt} Content-Disposition 不符：{disposition!r}"
        )
        match = DISPOSITION_RE.match(disposition)
        assert match, disposition
        assert match.group("id8") == job_id[:8]
        assert match.group("ext") == fmt
        decoded = unquote(match.group("utf8"))
        assert decoded == f"客服通话_2026_12_23-{job_id[:8]}.{fmt}"
        assert all(ord(ch) < 128 for ch in match.group("utf8"))
        # ASCII 兜底文件名仅含 ASCII
        assert f'filename="callscribe-{job_id[:8]}.{fmt}"' in disposition

    # 缺省 format → txt
    default_resp = client.get(f"/api/jobs/{job_id}/export")
    assert default_resp.status_code == 200
    assert default_resp.headers["content-type"].lower() == EXPORT_CONTENT_TYPES["txt"].lower()
    assert default_resp.content.decode("utf-8").startswith("CallScribe 通话转写记录\n")


def test_export_filename_slug_edge_cases(client):
    """display_slug：非法字符替换 _、去首尾 _ 与 .、截断 60、空则 callscribe（API §3.10）。"""
    cases = [
        ("a\\b:c*d?e\"f<g>h|i", "a_b_c_d_e_f_g_h_i"),
        ("  ..前沿 标题..  ", "前沿_标题"),
        ("!!!", "!!!"),
        ("x" * 80, "x" * 60),
    ]
    wav = synth_wav(1.0, 1, 16000)
    for raw_title, expected_slug in cases:
        resp = upload_job(client, wav, "slug_case.wav", title=raw_title)
        assert resp.status_code == 202, resp.text
        created = resp.json()
        # 标题 strip 后原文保存
        assert created["title"] == raw_title.strip()[:120]
        detail = wait_terminal(client, created["id"])
        assert detail["status"] == "completed"
        exp = _export(client, created["id"], "txt")
        assert exp.status_code == 200
        disposition = exp.headers["content-disposition"]
        match = DISPOSITION_RE.match(disposition)
        assert match, disposition
        slug = unquote(match.group("utf8"))[: -len(f"-{created['id'][:8]}.txt")]
        assert slug == expected_slug, f"title={raw_title!r} → slug={slug!r}，期望 {expected_slug!r}"
        assert display_slug(raw_title) == expected_slug

    # 清洗后为空 → callscribe
    resp = upload_job(client, wav, "slug_empty.wav", title="....")
    assert resp.status_code == 202
    created = resp.json()
    detail = wait_terminal(client, created["id"])
    assert detail["status"] == "completed"
    disposition = _export(client, created["id"], "md").headers["content-disposition"]
    assert f"filename*=UTF-8''callscribe-{created['id'][:8]}.md" in disposition


# ---------------------------------------------------------------------------
# 各格式内容
# ---------------------------------------------------------------------------
def test_export_txt_exact_content(client):
    detail = _demo_detail(client, seconds=15.0, title="TXT 校验")
    resp = _export(client, detail["id"], "txt")
    assert resp.status_code == 200
    raw = resp.content
    assert not raw.startswith(b"\xef\xbb\xbf"), "TXT 必须 UTF-8 无 BOM"
    assert b"\r\n" not in raw, "TXT 换行必须为 \\n"
    text = raw.decode("utf-8")
    expected = _expected_txt(detail)
    assert text == expected
    lines = text.split("\n")
    assert lines[0] == "CallScribe 通话转写记录"
    assert lines[1] == "标题：TXT 校验"
    assert lines[2] == f"原始文件：{detail['original_filename']}"
    assert lines[3] == f"转写时间：{detail['completed_at']}"
    assert lines[4] == "时长：00:15"
    assert lines[5] == "引擎：demo（演示引擎，非真实语音识别结果）"
    assert lines[6] == DEMO_TXT_LINE
    assert lines[7] == ""
    seg_lines = [ln for ln in lines[8:] if ln]
    assert len(seg_lines) == detail["segment_count"]
    assert all(re.match(r"^\[\d{2}:\d{2}\] .+：.+$", ln) for ln in seg_lines)
    assert any(ln.startswith("[00:00] 坐席：") for ln in seg_lines)
    assert any(" 客户：" in ln for ln in seg_lines)


def test_export_srt_exact_content(client):
    detail = _demo_detail(client, seconds=15.0, title="SRT 校验")
    resp = _export(client, detail["id"], "srt")
    assert resp.status_code == 200
    text = resp.content.decode("utf-8")
    expected = _expected_srt(detail)
    assert text == expected

    blocks = text.strip("\n").split("\n\n")
    assert len(blocks) == detail["segment_count"] + 1  # 演示提示 cue + 每个分段
    first = blocks[0].split("\n")
    assert first == ["1", "00:00:00,000 --> 00:00:01,000", DEMO_SRT_TEXT]
    for i, block in enumerate(blocks):
        lines = block.split("\n")
        assert len(lines) == 3, f"每个 SRT cue 应为 3 行：{block!r}"
        assert lines[0] == str(i + 1), "序号应从 1 连续递增"
        assert SRT_TIME_LINE_RE.match(lines[1]), f"时间行格式不符：{lines[1]!r}"
        if i == 0:
            assert lines[1] == "00:00:00,000 --> 00:00:01,000"
            assert lines[2] == DEMO_SRT_TEXT
        else:
            seg = detail["segments"][i - 1]
            assert lines[1] == f"{expected_srt_ts(seg['start'])} --> {expected_srt_ts(seg['end'])}"
            assert lines[2] == f"{seg['speaker_name']}：{seg['text']}"


def test_export_markdown_exact_content(client):
    detail = _demo_detail(client, seconds=15.0, title="Markdown 校验")
    resp = _export(client, detail["id"], "md")
    assert resp.status_code == 200
    text = resp.content.decode("utf-8")
    expected = _expected_md(detail)
    assert text == expected

    # 演示标注位置：标题之后、元信息表之前
    idx_title = text.index("# Markdown 校验")
    idx_quote = text.index(DEMO_MD_LINE)
    idx_table = text.index("| 项目 | 内容 |")
    assert idx_title < idx_quote < idx_table
    assert "| 时长 | 00:15 |" in text
    assert "| 声道 | 2 声道（双声道） |" in text
    assert "| 引擎 | demo（演示引擎） |" in text
    assert "| 摘要来源 | 规则摘要 |" in text
    assert "\n## 摘要\n" in text
    assert "\n### 关键要点\n" in text
    assert "\n### 待办事项\n" in text
    assert "\n### 关键词\n" in text
    assert "\n## 转写全文\n" in text
    summary = detail["summary"]
    for kp in summary["key_points"]:
        assert f"- {kp}" in text
    for item in summary["action_items"]:
        assert f"- [ ] {item}" in text
    assert " ".join(f"`{kw}`" for kw in summary["keywords"]) in text
    for seg in detail["segments"]:
        assert f"**[{expected_txt_ts(seg['start'])}] {seg['speaker_name']}**：{seg['text']}" in text


def test_export_docx_openable_and_structure(client):
    detail = _demo_detail(client, seconds=15.0, title="Word 校验")
    resp = _export(client, detail["id"], "docx")
    assert resp.status_code == 200
    assert resp.content[:4] == b"PK\x03\x04", "DOCX 应为 ZIP 容器"
    doc = Document(io.BytesIO(resp.content))
    paras = doc.paragraphs
    summary = detail["summary"]
    key_points = summary["key_points"]
    action_items = summary["action_items"]
    keywords = summary["keywords"]
    segments = detail["segments"]

    expected_count = (
        1  # 标题
        + 1  # 演示提示
        + 6  # 元信息
        + 1 + 1  # Heading 摘要 + 正文
        + 1 + max(len(key_points), 1)  # Heading 关键要点 + 条目
        + 1 + max(len(action_items), 1)  # Heading 待办事项 + 条目
        + 1 + 1  # Heading 关键词 + 段落
        + 1 + len(segments)  # Heading 转写全文 + 分段
    )
    assert len(paras) == expected_count, f"DOCX 段落数不符：{len(paras)} != {expected_count}"

    idx = 0
    # 1. 标题（Title 样式，Heading 0）
    assert paras[idx].style.name == "Title"
    assert paras[idx].text == "Word 校验"
    idx += 1
    # 2. 演示提示（加粗，颜色 B8651B）
    hint = paras[idx]
    assert hint.text == DEMO_DOCX_TEXT
    assert len(hint.runs) == 1 and hint.runs[0].bold is True
    assert str(hint.runs[0].font.color.rgb) == "B8651B"
    idx += 1
    # 3. 元信息（标签加粗 + 值）
    meta = [
        ("原始文件", detail["original_filename"]),
        ("转写时间", detail["completed_at"]),
        ("时长", "00:15"),
        ("声道", "2 声道（双声道）"),
        ("引擎", "demo（演示引擎）"),
        ("摘要来源", "规则摘要"),
    ]
    for label, value in meta:
        p = paras[idx]
        assert p.text == f"{label}：{value}", f"元信息段落不符：{p.text!r}"
        assert p.runs[0].text == f"{label}：" and p.runs[0].bold is True
        assert p.runs[1].text == value
        idx += 1
    # 4. 摘要
    assert paras[idx].style.name == "Heading 1" and paras[idx].text == "摘要"
    idx += 1
    assert paras[idx].style.name != "Heading 1"
    assert paras[idx].text == summary["summary"]
    idx += 1
    # 5. 关键要点
    assert paras[idx].style.name == "Heading 2" and paras[idx].text == "关键要点"
    idx += 1
    if key_points:
        for kp in key_points:
            assert paras[idx].style.name == "List Bullet" and paras[idx].text == kp
            idx += 1
    else:
        assert paras[idx].text == "暂无要点"
        idx += 1
    # 6. 待办事项
    assert paras[idx].style.name == "Heading 2" and paras[idx].text == "待办事项"
    idx += 1
    if action_items:
        for item in action_items:
            assert paras[idx].style.name == "List Bullet" and paras[idx].text == item
            idx += 1
    else:
        assert paras[idx].text == "未识别到明确待办事项"
        idx += 1
    # 7. 关键词
    assert paras[idx].style.name == "Heading 2" and paras[idx].text == "关键词"
    idx += 1
    assert paras[idx].text == "、".join(keywords)
    idx += 1
    # 8. 转写全文
    assert paras[idx].style.name == "Heading 1" and paras[idx].text == "转写全文"
    idx += 1
    for seg in segments:
        p = paras[idx]
        ts = expected_txt_ts(seg["start"])
        assert p.text == f"[{ts}] {seg['speaker_name']}：{seg['text']}"
        assert p.runs[0].text == f"[{ts}] "
        assert p.runs[1].text == seg["speaker_name"] and p.runs[1].bold is True
        assert p.runs[2].text == f"：{seg['text']}"
        idx += 1
    assert idx == len(paras)

    # 文档整体包含标题 / 说话人 / 演示提示 / 正文；无表格、无图片、无页眉页脚
    full_text = "\n".join(p.text for p in paras)
    assert "Word 校验" in full_text and DEMO_DOCX_TEXT in full_text
    assert "坐席" in full_text and "客户" in full_text
    for seg in segments:
        assert seg["text"] in full_text
    assert len(doc.tables) == 0 and len(doc.inline_shapes) == 0
    header_text = "".join(p.text for section in doc.sections for p in section.header.paragraphs)
    footer_text = "".join(p.text for section in doc.sections for p in section.footer.paragraphs)
    assert header_text == "" and footer_text == ""


def test_export_json_structure_and_equality_with_detail(client):
    detail = _demo_detail(client, seconds=12.0, title="JSON 校验")
    resp = _export(client, detail["id"], "json")
    assert resp.status_code == 200
    raw_text = resp.content.decode("utf-8")
    assert "\\u" not in raw_text, "JSON 应 ensure_ascii=False 输出中文原文"
    assert "JSON 校验" in raw_text
    body = json.loads(raw_text)
    assert set(body.keys()) == {"schema_version", "exported_at", "app", "notice", "job"}
    assert body["schema_version"] == "1.0"
    assert ISO_Z_RE.match(body["exported_at"]), body["exported_at"]
    assert body["app"] == {"name": "CallScribe", "version": "0.1.0"}
    assert body["notice"] == DEMO_JSON_NOTICE
    assert body["job"] == detail, "JSON 导出的 job 应与 GET /api/jobs/{id} 结构、取值完全一致"
    assert body["job"]["is_demo"] is True and body["job"]["summary"]["source"] == "rule"
    assert len(body["job"]["segments"]) == detail["segment_count"]
    # 再次导出：exported_at 合法，job 不变
    resp2 = _export(client, detail["id"], "json")
    assert resp2.status_code == 200
    assert resp2.json()["job"] == detail


def test_export_mono_channel_labels(client):
    detail = _demo_detail(client, seconds=4.0, audio_mode="mono", title="单声道导出")
    assert detail["audio_mode"] == "mono" and detail["channels"] == 1

    txt = _export(client, detail["id"], "txt").content.decode("utf-8")
    assert txt == _expected_txt(detail)
    assert "[00:00] 说话人 1：" in txt

    md = _export(client, detail["id"], "md").content.decode("utf-8")
    assert md == _expected_md(detail)
    assert "| 声道 | 1 声道（单声道） |" in md

    doc = Document(io.BytesIO(_export(client, detail["id"], "docx").content))
    texts = [p.text for p in doc.paragraphs]
    assert "声道：1 声道（单声道）" in texts
    srt = _export(client, detail["id"], "srt").content.decode("utf-8")
    assert srt == _expected_srt(detail)


# ---------------------------------------------------------------------------
# 错误路径
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("fmt", ["pdf", "TXT", "MD", "doc", ""])
def test_export_invalid_format_returns_400(client, fmt):
    detail = _demo_detail(client, seconds=4.0, audio_mode="mono", title="格式错误")
    resp = _export(client, detail["id"], fmt)
    err = assert_error(resp, 400, "INVALID_EXPORT_FORMAT")
    assert err["message"].startswith(f"不支持的导出格式：{fmt}（可选：txt、srt、md、docx、json）")
    assert err["details"] is None
    assert "attachment" not in resp.headers.get("content-disposition", "")


def test_export_unknown_job_returns_404(client):
    resp = _export(client, "f" * 32, "txt")
    assert_error(resp, 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    resp = _export(client, "bad-id", "json")
    assert_error(resp, 404, "JOB_NOT_FOUND")
    resp = _export(client, "A" * 32, "txt")
    assert_error(resp, 404, "JOB_NOT_FOUND")


def test_export_not_completed_returns_409(client):
    # failed 任务：所有格式均 409 EXPORT_NOT_READY
    resp = upload_job(client, CORRUPT_WAV, "export_failed.wav")
    assert resp.status_code == 202
    failed_id = resp.json()["id"]
    failed = wait_terminal(client, failed_id)
    assert failed["status"] == "failed"
    for fmt in FORMATS:
        resp = _export(client, failed_id, fmt)
        err = assert_error(resp, 409, "EXPORT_NOT_READY", "任务尚未完成，暂不能导出")
        assert err["details"] is None
        assert "attachment" not in resp.headers.get("content-disposition", "")
