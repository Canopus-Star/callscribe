"""上传与任务流程（demo 引擎）契约测试（API.md §3.4 / §3.6，DESIGN.md §6 / §7.4 / §7.7.1）。"""

from __future__ import annotations

from cs_helpers import (
    AGENT_LINES,
    CUSTOMER_LINES,
    JOB_LIST_ITEM_KEYS,
    MONO_LINES,
    assert_cache_no_store,
    assert_completed_demo,
    assert_iso_z,
    assert_job_detail_shape,
    assert_list_item_shape,
    expected_txt_ts,
    match_line_cycle,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)

# DESIGN §7.7.1 内置关键词词表（有序）
KEYWORD_VOCAB = [
    "账单", "套餐", "扣费", "费用", "增值服务", "退款", "订单", "到账", "宽带", "网络",
    "故障", "维修", "上门", "预约", "停机", "保号", "续费", "优惠", "活动", "发票",
    "验证码", "密码", "回访", "投诉", "核查",
]
ACTION_TRIGGERS = [
    "请", "需要", "麻烦", "建议", "务必", "记得", "稍后", "回访", "安排", "预约",
    "确认", "提交", "发送", "核实", "办理", "准备", "留意",
]
SENTENCE_DELIMITERS = set("。！？!?；;\n")


def _split_sentences(text: str) -> list[str]:
    out: list[str] = []
    buf = ""
    for ch in text or "":
        buf += ch
        if ch in SENTENCE_DELIMITERS:
            piece = buf.strip()
            if piece:
                out.append(piece)
            buf = ""
    rest = buf.strip()
    if rest:
        out.append(rest)
    return out


def _expected_keywords(detail: dict) -> list[str]:
    all_text = "".join(seg["text"] for seg in detail["segments"])
    counts = []
    for idx, word in enumerate(KEYWORD_VOCAB):
        c = all_text.count(word)
        if c >= 1:
            counts.append((c, idx, word))
    counts.sort(key=lambda item: (-item[0], item[1]))
    keywords = [word for _c, _idx, word in counts[:6]]
    return keywords or ["通话记录"]


def _expected_action_items(detail: dict) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for seg in detail["segments"]:
        name = seg["speaker_name"]
        for sentence in _split_sentences(seg["text"]):
            s = sentence.strip()
            if not (8 <= len(s) <= 48):
                continue
            if not any(t in s for t in ACTION_TRIGGERS):
                continue
            if s in seen:
                continue
            seen.add(s)
            out.append(f"{name}：{s}")
            if len(out) >= 5:
                return out
    return out


def _all_sentences(detail: dict) -> list[str]:
    return [s.strip() for seg in detail["segments"] for s in _split_sentences(seg["text"]) if s.strip()]


def test_upload_dual_wav_full_flow(client, data_dir):
    """双声道合成 WAV → 202 → 轮询 completed：字段、说话人、分段、规则摘要、存储路径（API §3.4 / §3.6）。"""
    wav = synth_wav(9.0, 2, 16000)
    filename = "客服通话_20261223.wav"

    resp = upload_job(client, wav, filename)
    assert resp.status_code == 202, resp.text
    assert_cache_no_store(resp)
    assert resp.headers["content-type"].split(";")[0].strip() == "application/json"
    created = resp.json()
    assert_job_detail_shape(created)
    job_id = created["id"]
    loc = resp.headers.get("location")
    if loc is not None:  # Location 为「建议附带」
        assert loc == f"/api/jobs/{job_id}"

    assert created["title"] == "客服通话_20261223"
    assert created["original_filename"] == filename
    assert created["file_ext"] == ".wav"
    assert created["file_size"] == len(wav)
    assert created["engine_requested"] == "auto"
    assert created["is_demo"] is False
    assert created["status"] in ("queued", "processing")
    if created["status"] == "queued":
        assert created["stage"] == "queued"
        assert created["stage_message"] == "排队等待中"
        assert created["progress"] == 0
        assert created["engine_used"] is None
        assert created["started_at"] is None
    assert created["completed_at"] is None
    assert created["summary"] is None and created["segments"] == [] and created["speakers"] == []
    assert_iso_z(created["created_at"], "created_at")

    # 上传文件由服务端以 uploads/{job_id}/audio{ext} 落盘（DESIGN §5.5 / §10.4）
    stored = data_dir / "uploads" / job_id / "audio.wav"
    assert stored.is_file(), f"上传文件应落盘到 {stored}"
    assert stored.read_bytes() == wav
    assert sorted(p.name for p in (data_dir / "uploads" / job_id).iterdir()) == ["audio.wav"]

    detail = wait_terminal(client, job_id)
    assert detail["id"] == job_id
    assert_completed_demo(detail, duration_ms=9000, audio_mode="dual")
    # 双声道应有多个分段并覆盖两个说话人
    assert len(detail["segments"]) >= 2
    assert {seg["speaker_id"] for seg in detail["segments"]} == {"spk0", "spk1"}
    assert all(seg["end"] <= 9.0 + 1e-9 for seg in detail["segments"])

    # 详情再查一次结果相同（已持久化）
    again = client.get(f"/api/jobs/{job_id}")
    assert again.status_code == 200
    assert again.json() == detail

    # 列表项字段集合与取值
    listing = client.get("/api/jobs")
    assert listing.status_code == 200
    lbody = listing.json()
    assert len(lbody["items"]) == 1
    item = lbody["items"][0]
    assert_list_item_shape(item)
    assert set(item.keys()) == JOB_LIST_ITEM_KEYS
    assert item["id"] == job_id
    assert item["title"] == detail["title"]
    assert item["original_filename"] == filename
    assert item["file_ext"] == ".wav"
    assert item["file_size"] == len(wav)
    assert item["duration_ms"] == 9000
    assert item["channels"] == 2 and item["audio_mode"] == "dual"
    assert item["status"] == "completed" and item["stage"] == "done" and item["progress"] == 100
    assert item["engine_used"] == "demo" and item["is_demo"] is True
    assert item["summary_source"] == "rule"
    assert item["error_code"] is None
    assert item["speaker_count"] == len(detail["speakers"])
    assert item["segment_count"] == detail["segment_count"]
    assert item["completed_at"] == detail["completed_at"]


def test_mono_wav_completes_with_single_speaker(client):
    """单声道 WAV → 仅 spk0 / 说话人 1 / speaker / channel 0（API §0.1 / DESIGN §6.4）。"""
    wav = synth_wav(6.0, 1, 16000)
    _created, detail = upload_and_wait(client, wav, "单声道录音.wav")

    assert_completed_demo(detail, duration_ms=6000, audio_mode="mono")
    speakers = detail["speakers"]
    assert [sp["speaker_id"] for sp in speakers] == ["spk0"]
    assert speakers[0] == {
        "speaker_id": "spk0",
        "name": "说话人 1",
        "default_name": "说话人 1",
        "role": "speaker",
        "channel": 0,
        "renamed": False,
        "segment_count": detail["segment_count"],
    }
    for seg in detail["segments"]:
        assert seg["speaker_id"] == "spk0"
        assert seg["speaker_name"] == "说话人 1"
        assert seg["role"] == "speaker"
        assert seg["channel"] == 0
        # 合并后的正文应是 MONO_LINES 中自某 offset 起的连续台词直接拼接（不插空格）
        assert match_line_cycle(seg["text"], MONO_LINES) is not None, f"单声道 demo 文本不在台词库循环内：{seg['text']!r}"
    summary = detail["summary"]
    assert summary["action_items"] == _expected_action_items(detail)
    assert summary["keywords"] == _expected_keywords(detail)
    assert f"共 {detail['segment_count']} 段发言（说话人 1 {detail['segment_count']} 段）" in summary["summary"]
    assert "坐席" not in summary["summary"] and "客户" not in summary["summary"]


def test_demo_dual_texts_follow_line_banks_and_timing(client):
    """demo 确定性规则：台词库循环、偶数段坐席/奇数段客户、单段 0.6–6.0 s、段间 0.15–0.45 s、起始 0（DESIGN §7.4）。"""
    _created, detail = upload_and_wait(client, synth_wav(15.0, 2, 16000), "规则校验.wav")
    assert_completed_demo(detail, duration_ms=15000, audio_mode="dual")
    segments = detail["segments"]
    assert 3 <= len(segments) <= 40

    # 偶数段 spk0/agent/ch0，奇数段 spk1/customer/ch1（双声道不合并，因相邻说话人不同）
    for i, seg in enumerate(segments):
        if i % 2 == 0:
            assert seg["speaker_id"] == "spk0" and seg["channel"] == 0 and seg["role"] == "agent"
        else:
            assert seg["speaker_id"] == "spk1" and seg["channel"] == 1 and seg["role"] == "customer"

    # 台词库循环：offset 未知（由 seed 决定），但必须按库顺序连续循环
    agent_texts = [seg["text"] for seg in segments if seg["speaker_id"] == "spk0"]
    customer_texts = [seg["text"] for seg in segments if seg["speaker_id"] == "spk1"]
    for bank, texts in ((AGENT_LINES, agent_texts), (CUSTOMER_LINES, customer_texts)):
        assert texts, "双声道应覆盖两个说话人"
        assert texts[0] in bank, f"台词不在 DESIGN §7.4 台词库内：{texts[0]!r}"
        offset = bank.index(texts[0])
        for k, text in enumerate(texts):
            assert text == bank[(offset + k) % len(bank)], f"台词未按库循环：k={k} {text!r}"


def test_demo_timing_invariants(client):
    """双声道 demo 分段时长/间隔/排序规则（DESIGN §7.4 伪代码 + §6.5 排序）。"""
    _created, detail = upload_and_wait(client, synth_wav(12.0, 2, 16000), "时序.wav")
    assert_completed_demo(detail, duration_ms=12000, audio_mode="dual")
    segments = detail["segments"]
    assert segments[0]["start"] == 0.0
    prev = None
    for seg in segments:
        dur = seg["end"] - seg["start"]
        assert 0.6 - 1e-9 <= dur <= 6.0 + 1e-9, f"单段时长应在 0.6–6.0 s：{seg}"
        if prev is not None:
            gap = seg["start"] - prev["end"]
            # 0.15–0.45 s，允许 2 位小数取整引入的 ±0.01 误差
            assert 0.14 - 1e-9 <= gap <= 0.46 + 1e-9, f"段间空隙应在 0.15–0.45 s：{gap}"
            assert seg["start"] >= prev["start"]
        prev = seg
    assert segments[-1]["end"] <= 12.0 + 1e-9


def test_rule_summary_exact_template_and_parts(client):
    """规则版摘要（DESIGN §7.7.1）：关键词/待办可从契约独立推导，概述为固定模板，要点取自句子。"""
    _created, detail = upload_and_wait(client, synth_wav(15.0, 2, 16000), "摘要.wav")
    assert_completed_demo(detail, duration_ms=15000, audio_mode="dual")
    summary = detail["summary"]

    expected_keywords = _expected_keywords(detail)
    assert summary["keywords"] == expected_keywords
    assert all(k in KEYWORD_VOCAB for k in summary["keywords"])

    expected_actions = _expected_action_items(detail)
    assert summary["action_items"] == expected_actions

    sentences = _all_sentences(detail)
    for kp in summary["key_points"]:
        core = kp[:-1] if kp.endswith("…") else kp
        assert len(kp) <= 41
        assert any(s.startswith(core) for s in sentences), f"关键要点应取自转写句子：{kp!r}"
    assert len(set(summary["key_points"])) == len(summary["key_points"])
    assert len(summary["key_points"]) <= 5
    if sentences and detail["segments"]:
        assert summary["key_points"], "存在句子时应有关键要点"

    # 固定模板（DESIGN §7.7.1 第 5 条）
    n = detail["segment_count"]
    a = sum(1 for s in detail["segments"] if s["speaker_id"] == "spk0")
    c = sum(1 for s in detail["segments"] if s["speaker_id"] == "spk1")
    assert a + c == n
    dur_ts = expected_txt_ts(detail["duration_ms"] / 1000.0)
    head = f"本次通话时长 {dur_ts}，共 {n} 段发言（坐席 {a} 段 / 客户 {c} 段）"
    kws = summary["keywords"]
    theme = (
        f"，内容主要围绕{kws[0]}、{kws[1]}等主题展开。" if len(kws) >= 2 else f"，内容主要围绕{kws[0]}展开。"
    )
    if summary["action_items"]:
        tail = f"识别到 {len(summary['action_items'])} 项待跟进/待办事项。"
    else:
        tail = "未识别到明确的待办事项。"
    expected_summary = (head + theme + tail)[:200]
    assert summary["summary"] == expected_summary
    assert len(summary["summary"]) <= 200


def test_demo_output_is_deterministic_for_same_duration_and_channels(client):
    """同一 (duration_ms, channels) 产生完全相同的分段与摘要内容，与文件名/标题/上传时间无关（DESIGN §7.4）。"""
    wav_a = synth_wav(8.0, 2, 16000)
    wav_b = synth_wav(8.0, 2, 16000)  # 与 wav_a 字节相同，但文件名/标题不同
    _c1, d1 = upload_and_wait(client, wav_a, "alpha-first.wav", title="第一次上传")
    _c2, d2 = upload_and_wait(client, wav_b, "beta-second.wav", title="第二次上传")

    assert_completed_demo(d1, duration_ms=8000, audio_mode="dual")
    assert_completed_demo(d2, duration_ms=8000, audio_mode="dual")
    assert d1["id"] != d2["id"]
    assert d1["title"] == "第一次上传" and d2["title"] == "第二次上传"

    def seg_sig(detail):
        return [
            (s["index"], s["start"], s["end"], s["speaker_id"], s["speaker_name"], s["role"], s["channel"], s["text"])
            for s in detail["segments"]
        ]

    assert seg_sig(d1) == seg_sig(d2)
    assert d1["speakers"] == d2["speakers"]
    for field in ("summary", "key_points", "action_items", "keywords", "source"):
        assert d1["summary"][field] == d2["summary"][field], f"摘要字段 {field} 应确定一致"


def test_title_rules_and_extension_normalization(client):
    """标题规则：缺省取文件名去扩展名；strip；截断 120；扩展名小写（API §3.4 / §1.1）。"""
    wav = synth_wav(1.5, 2, 16000)
    cases = [
        ({"filename": "客服通话_20261223.wav", "title": None}, "客服通话_20261223", ".wav"),
        ({"filename": "no_title.wav", "title": "  12月23日宽带故障回访  "}, "12月23日宽带故障回访", ".wav"),
        ({"filename": "空白标题源.wav", "title": "   "}, "空白标题源", ".wav"),
        ({"filename": "CALL.WAV", "title": None}, "CALL", ".wav"),
        ({"filename": "长标题.wav", "title": "长" * 150}, "长" * 120, ".wav"),
        ({"filename": "mixed.Case.WaV", "title": None}, "mixed.Case", ".wav"),
    ]
    created_ids: list[str] = []
    for kwargs, expected_title, expected_ext in cases:
        resp = upload_job(client, wav, kwargs["filename"], title=kwargs["title"])
        assert resp.status_code == 202, resp.text
        created = resp.json()
        assert created["title"] == expected_title, f"{kwargs} → {created['title']!r}"
        assert len(created["title"]) <= 120
        assert created["file_ext"] == expected_ext
        assert created["original_filename"] == kwargs["filename"]
        created_ids.append(created["id"])
    for job_id in created_ids:
        detail = wait_terminal(client, job_id)
        assert detail["status"] == "completed"
        assert detail["engine_used"] == "demo"


def test_upload_engine_and_language_form_fields(client):
    """表单 engine / language：echo 到 engine_requested 与生效 language（API §3.4 / §1.1）。"""
    wav = synth_wav(2.0, 2, 16000)
    resp = upload_job(client, wav, "explicit.wav", engine="demo", language="zh")
    assert resp.status_code == 202, resp.text
    created = resp.json()
    assert created["engine_requested"] == "demo"
    detail = wait_terminal(client, created["id"])
    assert detail["status"] == "completed"
    assert detail["engine_requested"] == "demo" and detail["engine_used"] == "demo"
    assert detail["language"] == "zh"
    assert detail["is_demo"] is True
