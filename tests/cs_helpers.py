"""契约驱动的测试辅助（常量与规则均抄自 docs/API.md 与 docs/DESIGN.md，不依赖 app.* 内部实现）。"""

from __future__ import annotations

import io
import math
import re
import struct
import time
import wave
from functools import lru_cache
from typing import Any, Iterable
from urllib.parse import quote

# ---------------------------------------------------------------------------
# 正则 / 字段集合（API.md §0 / §1）
# ---------------------------------------------------------------------------
ISO_Z_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
SRT_TIME_LINE_RE = re.compile(r"^\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}$")

JOB_DETAIL_KEYS = {
    "id", "title", "original_filename", "file_ext", "file_size",
    "duration_ms", "duration_sec", "channels", "sample_rate", "audio_mode",
    "status", "stage", "stage_message", "progress",
    "engine_requested", "engine_used", "is_demo", "language",
    "error_code", "error_message",
    "created_at", "updated_at", "started_at", "completed_at",
    "segment_count", "char_count", "speakers", "summary", "segments",
}
JOB_LIST_ITEM_KEYS = {
    "id", "title", "original_filename", "file_ext", "file_size",
    "duration_ms", "channels", "audio_mode",
    "status", "stage", "progress", "engine_used", "is_demo", "summary_source",
    "error_code", "speaker_count", "segment_count",
    "created_at", "updated_at", "completed_at",
}
JOB_LIST_FORBIDDEN_KEYS = {
    "segments", "summary", "speakers", "stage_message", "error_message",
    "language", "engine_requested", "sample_rate", "started_at",
}
SPEAKER_KEYS = {"speaker_id", "name", "default_name", "role", "channel", "renamed", "segment_count"}
SEGMENT_KEYS = {"index", "start", "end", "speaker_id", "speaker_name", "role", "channel", "text"}
SUMMARY_RULE_KEYS = {"summary", "key_points", "action_items", "keywords", "source", "generated_at"}

HEALTH_KEYS = {
    "status", "app", "version", "api_version", "server_time", "data_dir",
    "ffmpeg", "engines", "auto_engine", "demo_mode", "llm", "queue",
}
SETTINGS_KEYS = {
    "default_engine", "language", "local_model", "cloud_asr", "llm",
    "max_upload_mb", "updated_at", "options", "engine_status",
}
OPTIONS_EXPECTED = {
    "default_engine": ["auto", "local", "cloud", "demo"],
    "language": ["auto", "zh", "en", "ja", "ko", "yue"],
    "local_model": ["tiny", "base", "small", "medium", "large-v3"],
}
STATS_KEYS = {
    "total_jobs", "queued_jobs", "processing_jobs", "completed_jobs", "failed_jobs",
    "total_duration_ms", "completed_duration_ms", "total_segments",
    "demo_jobs", "local_jobs", "cloud_jobs",
    "summary_rule", "summary_llm", "generated_at",
}
LIST_RESPONSE_KEYS = {"items", "total", "page", "page_size", "pages"}

EXPORT_CONTENT_TYPES = {
    "txt": "text/plain; charset=utf-8",
    "srt": "application/x-subrip; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "json": "application/json; charset=utf-8",
}

STATUS_STAGE_LEGAL = {
    "queued": {"queued"},
    "processing": {"probing", "extracting", "transcribing", "merging", "summarizing"},
    "completed": {"done"},
    "failed": {"failed"},
}
STAGE_ORDER = ["probing", "extracting", "transcribing", "merging", "summarizing"]

# DESIGN §7.4 固定台词库（用于校验 demo 输出确实来自台词库并按 offset 循环）
AGENT_LINES = (
    "您好，很高兴为您服务，请问有什么可以帮您？",
    "好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。",
    "您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。",
    "根据系统显示，您本月有一笔三十八元的增值服务费用。",
    "这项业务需要您本人确认后才能办理，我这边可以帮您登记回访。",
    "建议您先检查一下宽带设备的指示灯状态，我稍后为您安排远程检测。",
    "如果您方便的话，请您提供一下订单编号，我帮您查询退款进度。",
    "退款一般会在三到五个工作日内原路退回到您的支付账户，请您留意到账通知。",
    "我这边已经帮您提交了优惠续费申请，预计两小时内生效。",
    "非常抱歉给您带来不便，我会把您的情况反馈给相关部门进行处理。",
    "请问您还需要办理停机保号业务吗？我这边可以马上为您操作。",
    "好的，已经为您预约了明天上午的维修师傅上门，请您保持电话畅通。",
    "另外提醒您，请勿向任何人透露短信验证码和密码。",
    "感谢您的来电，若还有其他问题可以随时拨打客服热线，祝您生活愉快。",
    "您可以通过订单页面查看退款进度，我这边也会同步跟进处理结果。",
    "请您稍等片刻，我正在为您查询最新的优惠活动详情。",
)
CUSTOMER_LINES = (
    "你好，我想咨询一下这个月的账单为什么比平时多了三十多块。",
    "我上个月明明已经取消了这个套餐，怎么还在扣费？",
    "我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。",
    "那你们什么时候能帮我处理好？我已经等了两天了。",
    "好的，那麻烦你帮我查一下订单编号，我这边报给你。",
    "我之前的退款申请提交了一周，到现在还没有到账。",
    "这个优惠续费的活动我可以参加吗？需要怎么确认？",
    "我同意办理停机保号，需要提供什么资料？",
    "能不能帮我预约一个上门维修的时间？最好明天上午。",
    "你们这个扣费确实不太合理，我希望尽快给我一个处理结果。",
    "好的，那我等你们的回访电话，谢谢。",
    "我还有一个问题，发票要怎么开？",
    "麻烦你帮我确认一下，退款是原路退回到银行卡吗？",
    "明白了，谢谢你这么耐心地帮我处理。",
    "我的手机刚刚收到了验证码，需要念给你听吗？",
    "请问这个优惠活动到什么时候结束？我想再考虑一下。",
)
MONO_LINES = (
    "您好，这里是客服中心，您的来电我们已经收到，正在为您转接人工坐席。",
    "本次通话将用于处理您的账单咨询，通话内容会被记录以便后续跟进。",
    "系统显示您本月账单金额为一百二十八元，其中包含三十八元的增值服务费用。",
    "您提到的宽带故障我们已经登记，维修人员会尽快与您联系预约上门时间。",
    "关于退款申请，我们已提交至财务部门处理，预计三到五个工作日到账。",
    "请您准备好订单编号和身份信息，以便我们核实后为您办理后续业务。",
    "优惠续费的活动需要在今天之内确认，逾期将恢复原价。",
    "如果需要办理停机保号，请稍后按照短信提示操作。",
    "感谢您的耐心等待，如果您还有其他问题，请随时联系我们。",
    "以上是本次通话的全部内容，祝您生活愉快。",
)

DEMO_TXT_LINE = "【演示数据】以下内容由演示引擎生成，非真实语音识别结果。"
DEMO_SRT_TEXT = "【演示数据】本字幕由演示引擎生成，非真实语音识别结果"
DEMO_MD_LINE = "> ⚠️ **演示数据**：本文件由演示引擎生成，非真实语音识别结果。"
DEMO_DOCX_TEXT = "演示数据：本文件由演示引擎生成，非真实语音识别结果。"
DEMO_JSON_NOTICE = "本文件由演示引擎生成，非真实语音识别结果"


# ---------------------------------------------------------------------------
# 合成音频
# ---------------------------------------------------------------------------
@lru_cache(maxsize=32)
def synth_wav(seconds: float = 4.0, channels: int = 2, rate: int = 16000) -> bytes:
    """合成 16-bit PCM WAV：双声道左右写入不同频率，带类似语音的幅度包络（确定性）。"""
    nframes = int(round(seconds * rate))
    frames = bytearray()
    for i in range(nframes):
        t = i / rate
        env = 0.55 + 0.45 * math.sin(2 * math.pi * 2.5 * t)
        left = int(0.32 * 32767 * env * math.sin(2 * math.pi * 320.0 * t))
        if channels == 2:
            right = int(0.32 * 32767 * env * math.sin(2 * math.pi * 520.0 * t))
            frames += struct.pack("<hh", left, right)
        else:
            frames += struct.pack("<h", left)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(bytes(frames))
    return buf.getvalue()


def wav_params(data: bytes) -> dict[str, int]:
    """读取 WAV 头信息（供 stub 上传的转码产物断言用）。"""
    with wave.open(io.BytesIO(data), "rb") as wav:
        return {
            "channels": wav.getnchannels(),
            "sample_width": wav.getsampwidth(),
            "rate": wav.getframerate(),
            "frames": wav.getnframes(),
        }


CORRUPT_WAV = b"this is definitely not a valid wav file" * 12


def _zero_frame_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"")
    return buf.getvalue()


ZERO_FRAME_WAV = _zero_frame_wav_bytes()


# ---------------------------------------------------------------------------
# 上传 / 轮询
# ---------------------------------------------------------------------------
def upload_job(
    client: Any,
    data: bytes,
    filename: str = "call_sample.wav",
    *,
    title: str | None = None,
    engine: str | None = None,
    language: str | None = None,
    content_type: str = "audio/wav",
) -> Any:
    form: dict[str, str] = {}
    if title is not None:
        form["title"] = title
    if engine is not None:
        form["engine"] = engine
    if language is not None:
        form["language"] = language
    files = {"file": (filename, data, content_type)}
    return client.post("/api/jobs", files=files, data=form or None)


def wait_terminal(client: Any, job_id: str, timeout: float = 20.0, interval: float = 0.02) -> dict[str, Any]:
    """轮询 GET /api/jobs/{id} 直到 completed / failed（DESIGN §12）。"""
    deadline = time.monotonic() + timeout
    last: dict[str, Any] | None = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200, f"GET detail -> {resp.status_code}: {resp.text[:200]}"
        last = resp.json()
        if last["status"] in ("completed", "failed"):
            return last
        time.sleep(interval)
    raise AssertionError(f"job {job_id} did not reach terminal state within {timeout}s; last={last}")


def upload_and_wait(
    client: Any,
    data: bytes,
    filename: str = "call_sample.wav",
    *,
    timeout: float = 20.0,
    **kwargs: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    resp = upload_job(client, data, filename, **kwargs)
    assert resp.status_code == 202, f"upload -> {resp.status_code}: {resp.text[:300]}"
    detail = wait_terminal(client, resp.json()["id"], timeout=timeout)
    return resp.json(), detail


# ---------------------------------------------------------------------------
# 断言辅助
# ---------------------------------------------------------------------------
def assert_iso_z(value: Any, field: str = "") -> str:
    assert isinstance(value, str) and ISO_Z_RE.match(value), f"{field} 不是 ISO 8601 UTC 秒精度时间：{value!r}"
    return value


def assert_cache_no_store(resp: Any) -> None:
    assert resp.headers.get("cache-control") == "no-store", f"Cache-Control 应为 no-store，实际 {resp.headers.get('cache-control')!r}"


def assert_error(resp: Any, status: int, code: str, message_contains: Any = None) -> dict[str, Any]:
    """统一错误体（API §2.1）：status + code + {code,message,details} + Cache-Control: no-store。"""
    assert resp.status_code == status, f"期望 HTTP {status}，实际 {resp.status_code}：{resp.text[:300]}"
    ctype = resp.headers.get("content-type", "")
    assert ctype.split(";")[0].strip().lower() == "application/json", f"错误响应 Content-Type 应为 JSON，实际 {ctype!r}"
    body = resp.json()
    assert isinstance(body, dict) and set(body.keys()) == {"error"}, f"错误体顶层键应仅 error：{body!r}"
    err = body["error"]
    assert set(err.keys()) == {"code", "message", "details"}, f"error 对象键集合不符：{err!r}"
    assert err["code"] == code, f"错误码期望 {code}，实际 {err['code']!r}（{err['message']!r}）"
    assert isinstance(err["message"], str) and err["message"].strip(), "message 必须是非空中文说明"
    assert "Traceback" not in err["message"] and "File \"" not in err["message"]
    assert err["details"] is None or isinstance(err["details"], (list, dict))
    if message_contains is not None:
        frags = [message_contains] if isinstance(message_contains, str) else list(message_contains)
        for frag in frags:
            assert frag in err["message"], f"错误 message 应包含 {frag!r}，实际 {err['message']!r}"
    assert_cache_no_store(resp)
    return err


def assert_validation_error(resp: Any, field: str | None = None, reason_contains: str | None = None) -> dict[str, Any]:
    err = assert_error(resp, 422, "VALIDATION_ERROR", "请求参数校验失败")
    details = err["details"]
    assert isinstance(details, list) and details, f"VALIDATION_ERROR 的 details 应为非空数组：{details!r}"
    for item in details:
        assert set(item.keys()) == {"field", "reason"}, item
        assert isinstance(item["field"], str) and item["field"], item
        assert isinstance(item["reason"], str) and item["reason"], item
    if field is not None:
        matched = [d for d in details if d["field"] == field]
        assert matched, f"details 中缺少字段 {field!r}：{details!r}"
        if reason_contains is not None:
            assert any(reason_contains in d["reason"] for d in matched), (
                f"字段 {field!r} 的 reason 应包含 {reason_contains!r}：{matched!r}"
            )
    return err


def error_messages(resp: Any) -> list[str]:
    """递归收集任意 JSON 响应中的 message 字符串（用于检查不含密钥）。"""
    out: list[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("message", "error_message", "fallback_reason", "detail") and isinstance(v, str):
                    out.append(v)
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(resp.json())
    return out


def assert_no_secret_in_text(text: str, secrets: Iterable[str], where: str = "响应") -> None:
    """文本（响应体 / 日志）中不得出现明文 API Key；对较长 Key 同时检查前缀，避免部分截断后泄漏。"""
    for secret in secrets:
        assert secret not in text, f"{where} 中出现明文 API Key（len={len(secret)}）"
        if len(secret) >= 16:
            assert secret[:12] not in text, f"{where} 中出现 API Key 前缀"


def assert_no_secret(resp: Any, secrets: Iterable[str], where: str = "响应") -> None:
    """按原始字节检查响应（适用于 JSON / 文本 / 二进制 DOCX 等所有导出），不依赖响应可被解析为 JSON。"""
    content = resp.content
    for secret in secrets:
        needle = secret.encode("utf-8")
        assert needle not in content, f"{where} 中出现明文 API Key（len={len(secret)}）"
        if len(secret) >= 16:
            assert secret[:12].encode("utf-8") not in content, f"{where} 中出现 API Key 前缀"
    ctype = resp.headers.get("content-type", "").lower()
    if "json" in ctype:
        try:
            data = resp.json()
        except Exception:
            data = None
        if data is not None:
            for msg in error_messages_from_obj(data):
                assert_no_secret_in_text(msg, secrets, where + ".message")


def error_messages_from_obj(data: Any) -> list[str]:
    out: list[str] = []

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in ("message", "error_message", "fallback_reason", "detail") and isinstance(v, str):
                    out.append(v)
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    return out


def assert_status_stage_consistent(detail: dict[str, Any]) -> None:
    """API §0.3：合法 (status, stage) 组合 + progress 区间。"""
    status = detail["status"]
    stage = detail["stage"]
    progress = detail["progress"]
    assert status in STATUS_STAGE_LEGAL, f"未知 status: {status!r}"
    assert stage in STATUS_STAGE_LEGAL[status], f"非法 (status, stage) 组合：({status}, {stage})"
    assert isinstance(progress, int) and not isinstance(progress, bool)
    assert 0 <= progress <= 100
    if status == "queued":
        assert stage == "queued" and progress == 0
    elif status == "completed":
        assert stage == "done" and progress == 100
    elif status == "processing":
        assert 1 <= progress <= 98
    elif status == "failed":
        assert progress < 100


def assert_job_detail_shape(detail: dict[str, Any]) -> None:
    assert isinstance(detail, dict)
    assert set(detail.keys()) == JOB_DETAIL_KEYS, (
        f"JobDetail 字段集合不符：多={sorted(set(detail.keys()) - JOB_DETAIL_KEYS)} "
        f"少={sorted(JOB_DETAIL_KEYS - set(detail.keys()))}"
    )
    assert isinstance(detail["id"], str) and HEX32_RE.match(detail["id"]), detail["id"]
    assert isinstance(detail["title"], str) and detail["title"] != ""
    assert isinstance(detail["original_filename"], str)
    assert isinstance(detail["file_ext"], str) and detail["file_ext"].startswith(".")
    assert isinstance(detail["file_size"], int) and detail["file_size"] > 0
    assert isinstance(detail["is_demo"], bool)
    assert isinstance(detail["stage_message"], str)
    for field in ("created_at", "updated_at"):
        assert_iso_z(detail[field], field)
    for field in ("started_at", "completed_at"):
        if detail[field] is not None:
            assert_iso_z(detail[field], field)
    assert detail["engine_requested"] in ("auto", "local", "cloud", "demo")
    assert detail["engine_used"] in (None, "local", "cloud", "demo")
    assert detail["is_demo"] == (detail["engine_used"] == "demo")
    assert isinstance(detail["segment_count"], int) and isinstance(detail["char_count"], int)
    assert isinstance(detail["speakers"], list) and isinstance(detail["segments"], list)
    assert_status_stage_consistent(detail)
    assert detail["language"] is None or detail["language"] in ("auto", "zh", "en", "ja", "ko", "yue")
    if detail["status"] != "completed":
        assert detail["speakers"] == [] and detail["segments"] == []
        assert detail["summary"] is None
        assert detail["segment_count"] == 0 and detail["char_count"] == 0
        assert detail["language"] is None
        if detail["status"] == "failed":
            assert isinstance(detail["error_code"], str) and detail["error_code"], "failed 任务必须有 error_code"
            assert isinstance(detail["error_message"], str) and detail["error_message"], "failed 任务必须有 error_message"
            assert "\n" not in detail["error_message"] and len(detail["error_message"]) <= 300
            assert detail["completed_at"] is not None
        else:
            assert detail["error_code"] is None and detail["error_message"] is None
            assert detail["completed_at"] is None
        if detail["status"] == "queued":
            assert detail["started_at"] is None
        else:
            assert detail["started_at"] is not None, "processing 任务应有 started_at"
    assert "transcript_text" not in detail and "stored_path" not in detail


def assert_list_item_shape(item: dict[str, Any]) -> None:
    assert set(item.keys()) == JOB_LIST_ITEM_KEYS, (
        f"JobListItem 字段集合不符：多={sorted(set(item.keys()) - JOB_LIST_ITEM_KEYS)} "
        f"少={sorted(JOB_LIST_ITEM_KEYS - set(item.keys()))}"
    )
    assert HEX32_RE.match(item["id"])
    assert isinstance(item["is_demo"], bool)
    assert isinstance(item["progress"], int) and 0 <= item["progress"] <= 100
    assert item["summary_source"] in (None, "rule", "llm")
    assert isinstance(item["speaker_count"], int) and isinstance(item["segment_count"], int)
    for field in ("created_at", "updated_at"):
        assert_iso_z(item[field], field)
    if item["completed_at"] is not None:
        assert_iso_z(item["completed_at"], "completed_at")
    for forbidden in JOB_LIST_FORBIDDEN_KEYS:
        assert forbidden not in item
    if item["status"] != "completed":
        assert item["speaker_count"] == 0 and item["segment_count"] == 0
        assert item["summary_source"] is None


def assert_speaker(speaker: dict[str, Any]) -> None:
    assert set(speaker.keys()) == SPEAKER_KEYS, f"Speaker 字段集合不符：{speaker!r}"
    assert speaker["speaker_id"] in ("spk0", "spk1")
    assert speaker["role"] in ("agent", "customer", "speaker")
    assert speaker["channel"] in (0, 1)
    assert isinstance(speaker["name"], str) and speaker["name"] != ""
    assert isinstance(speaker["default_name"], str) and speaker["default_name"] != ""
    assert isinstance(speaker["renamed"], bool)
    assert speaker["renamed"] == (speaker["name"] != speaker["default_name"])
    assert isinstance(speaker["segment_count"], int) and speaker["segment_count"] >= 0


def assert_segment(seg: dict[str, Any]) -> None:
    assert set(seg.keys()) == SEGMENT_KEYS, f"Segment 字段集合不符：{seg!r}"
    assert isinstance(seg["index"], int) and not isinstance(seg["index"], bool)
    assert isinstance(seg["start"], (int, float)) and isinstance(seg["end"], (int, float))
    assert round(float(seg["start"]), 2) == float(seg["start"]), f"start 应四舍五入到 2 位小数：{seg['start']!r}"
    assert round(float(seg["end"]), 2) == float(seg["end"]), f"end 应四舍五入到 2 位小数：{seg['end']!r}"
    assert seg["start"] >= 0
    assert seg["end"] > seg["start"], f"end 必须大于 start：{seg!r}"
    assert seg["speaker_id"] in ("spk0", "spk1")
    assert seg["role"] in ("agent", "customer", "speaker")
    assert seg["channel"] in (0, 1)
    assert isinstance(seg["speaker_name"], str) and seg["speaker_name"] != ""
    assert isinstance(seg["text"], str) and seg["text"].strip() != ""


def assert_segments_consistent(detail: dict[str, Any]) -> None:
    """分段：index 连续、按 index 升序、时间有序、与 speakers 一致、count/char_count 一致（API §1.1 / DESIGN §6.5）。"""
    segments = detail["segments"]
    speakers = detail["speakers"]
    duration_sec = detail["duration_ms"] / 1000.0
    assert segments, "completed 任务应有分段"
    assert [s["index"] for s in segments] == list(range(len(segments))), "index 应为 0..n-1 连续"
    by_id = {sp["speaker_id"]: sp for sp in speakers}
    assert [sp["speaker_id"] for sp in speakers] == sorted(sp["speaker_id"] for sp in speakers)
    assert [sp["channel"] for sp in speakers] == sorted(sp["channel"] for sp in speakers)
    for sp in speakers:
        assert_speaker(sp)
    prev_start = -1.0
    counts = {sp["speaker_id"]: 0 for sp in speakers}
    for i, seg in enumerate(segments):
        assert_segment(seg)
        assert seg["index"] == i
        assert seg["start"] >= prev_start, f"分段未按时间有序：{segments[i - 1]!r} -> {seg!r}"
        prev_start = seg["start"]
        assert seg["end"] <= duration_sec + 1e-6, f"分段超出音频时长：{seg!r} / {duration_sec}"
        assert seg["speaker_id"] in by_id, f"分段引用了不存在的说话人：{seg['speaker_id']}"
        sp = by_id[seg["speaker_id"]]
        assert seg["speaker_name"] == sp["name"], "speaker_name 应为说话人当前展示名"
        assert seg["role"] == sp["role"]
        assert seg["channel"] == sp["channel"]
        counts[seg["speaker_id"]] += 1
    for sp in speakers:
        assert sp["segment_count"] == counts[sp["speaker_id"]], f"说话人分段数不符：{sp!r} vs {counts}"
    assert detail["segment_count"] == len(segments)
    assert detail["char_count"] == sum(len(s["text"]) for s in segments)


def assert_completed_demo(
    detail: dict[str, Any],
    *,
    duration_ms: int,
    audio_mode: str,
    engine_requested: str = "auto",
) -> None:
    """已完成的 demo 任务不变量（API §3.6 / DESIGN §6.4 / §7.4）。"""
    assert_job_detail_shape(detail)
    assert detail["status"] == "completed"
    assert detail["stage"] == "done"
    assert detail["progress"] == 100
    assert "完成" in detail["stage_message"]
    assert detail["duration_ms"] == duration_ms
    assert detail["duration_sec"] == round(duration_ms / 1000.0, 1)
    assert detail["channels"] == (2 if audio_mode == "dual" else 1)
    assert detail["sample_rate"] == 16000
    assert detail["audio_mode"] == audio_mode
    assert detail["engine_requested"] == engine_requested
    assert detail["engine_used"] == "demo"
    assert detail["is_demo"] is True
    assert detail["language"] == "zh"
    assert detail["error_code"] is None and detail["error_message"] is None
    assert_iso_z(detail["started_at"], "started_at")
    assert_iso_z(detail["completed_at"], "completed_at")
    assert detail["created_at"] <= detail["started_at"] <= detail["completed_at"]

    speakers = detail["speakers"]
    if audio_mode == "dual":
        assert [sp["speaker_id"] for sp in speakers] == ["spk0", "spk1"]
        assert speakers[0]["name"] == "坐席" and speakers[0]["default_name"] == "坐席"
        assert speakers[0]["role"] == "agent" and speakers[0]["channel"] == 0
        assert speakers[0]["renamed"] is False
        assert speakers[1]["name"] == "客户" and speakers[1]["default_name"] == "客户"
        assert speakers[1]["role"] == "customer" and speakers[1]["channel"] == 1
        assert speakers[1]["renamed"] is False
    else:
        assert len(speakers) == 1
        spk = speakers[0]
        assert spk["speaker_id"] == "spk0"
        assert spk["name"] == "说话人 1" and spk["default_name"] == "说话人 1"
        assert spk["role"] == "speaker" and spk["channel"] == 0
        assert spk["renamed"] is False

    assert_segments_consistent(detail)
    assert_rule_summary(detail["summary"], detail)
    assert "model" not in detail["summary"] and "fallback_reason" not in detail["summary"]


def assert_rule_summary(
    summary: dict[str, Any],
    detail: dict[str, Any],
    *,
    fallback: bool = False,
) -> None:
    """规则版摘要不变量（API §1.3 / DESIGN §7.7.1）。"""
    assert isinstance(summary, dict)
    expected_keys = SUMMARY_RULE_KEYS | ({"fallback_reason"} if fallback else set())
    assert set(summary.keys()) == expected_keys, (
        f"规则摘要字段集合不符：{sorted(summary.keys())}（期望 {sorted(expected_keys)}）"
    )
    assert summary["source"] == "rule"
    assert summary.get("model") is None
    if not fallback:
        assert "fallback_reason" not in summary
    text = summary["summary"]
    assert isinstance(text, str) and text.strip() and len(text) <= 200
    key_points = summary["key_points"]
    assert isinstance(key_points, list) and len(key_points) <= 5
    for kp in key_points:
        assert isinstance(kp, str) and kp.strip() and len(kp) <= 41  # 40 字 + 省略号
    action_items = summary["action_items"]
    assert isinstance(action_items, list) and len(action_items) <= 5
    for item in action_items:
        assert isinstance(item, str) and "：" in item, f"待办格式应为「说话人名：句子」：{item!r}"
        name, sentence = item.split("：", 1)
        assert name and sentence.strip()
        assert 8 <= len(sentence) <= 48, f"待办句长应在 8–48 字：{len(sentence)} {sentence!r}"
    keywords = summary["keywords"]
    assert isinstance(keywords, list) and 1 <= len(keywords) <= 6, f"关键词应为 1–6 个：{keywords!r}"
    assert all(isinstance(k, str) and k.strip() for k in keywords)
    assert_iso_z(summary["generated_at"], "summary.generated_at")

    # 固定模板（DESIGN §7.7.1 第 5 条）
    n = detail["segment_count"]
    dur_ts = expected_txt_ts(detail["duration_ms"] / 1000.0)
    if detail["audio_mode"] == "dual":
        a = sum(1 for s in detail["segments"] if s["speaker_id"] == "spk0")
        c = sum(1 for s in detail["segments"] if s["speaker_id"] == "spk1")
        dist = f"坐席 {a} 段 / 客户 {c} 段"
    else:
        dist = f"说话人 1 {n} 段"
    head = f"本次通话时长 {dur_ts}，共 {n} 段发言（{dist}）"
    assert text.startswith(head), f"摘要应以固定模板开头：{head!r}，实际 {text!r}"
    if len(keywords) >= 2:
        theme = f"，内容主要围绕{keywords[0]}、{keywords[1]}等主题展开。"
    else:
        theme = f"，内容主要围绕{keywords[0]}展开。"
    assert theme in text, f"摘要主题句应为 {theme!r}，实际 {text!r}"
    if action_items:
        assert f"识别到 {len(action_items)} 项待跟进/待办事项。" in text
    else:
        assert "未识别到明确的待办事项。" in text


def assert_llm_summary(summary: dict[str, Any], *, model: str, max_key_points: int = 6, max_action: int = 5, max_keywords: int = 8) -> None:
    """LLM 摘要字段（API §1.3 / DESIGN §7.7.2）。"""
    assert isinstance(summary, dict)
    assert set(summary.keys()) == SUMMARY_RULE_KEYS | {"model"}, f"LLM 摘要字段集合不符：{sorted(summary.keys())}"
    assert summary["source"] == "llm"
    assert summary["model"] == model
    assert "fallback_reason" not in summary
    assert isinstance(summary["summary"], str) and summary["summary"].strip()
    assert isinstance(summary["key_points"], list) and len(summary["key_points"]) <= max_key_points
    assert isinstance(summary["action_items"], list) and len(summary["action_items"]) <= max_action
    assert isinstance(summary["keywords"], list) and len(summary["keywords"]) <= max_keywords
    for field in ("key_points", "action_items", "keywords"):
        for item in summary[field]:
            assert isinstance(item, str) and item.strip()
    assert_iso_z(summary["generated_at"], "summary.generated_at")


# ---------------------------------------------------------------------------
# 时间 / 文件名规则（DESIGN §6.5 / API §3.10，独立重写）
# ---------------------------------------------------------------------------
def expected_txt_ts(seconds: float) -> str:
    total = int(float(seconds) + 1e-9)  # 秒向下取整
    hours, rem = divmod(max(0, total), 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def expected_srt_ts(seconds: float) -> str:
    ms = int(round(float(seconds) * 1000))
    ms = max(0, ms)
    total_sec, millis = divmod(ms, 1000)
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def display_slug(title: str) -> str:
    cleaned = "".join(ch for ch in (title or "") if ord(ch) >= 32 and ord(ch) != 127)
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", cleaned)
    cleaned = cleaned.strip("_.")
    cleaned = cleaned[:60]
    return cleaned or "callscribe"


def expected_content_disposition(job_id: str, title: str, ext: str) -> str:
    slug = display_slug(title)
    asc = f"callscribe-{job_id[:8]}.{ext}"
    utf8 = f"{slug}-{job_id[:8]}.{ext}"
    return f"attachment; filename=\"{asc}\"; filename*=UTF-8''{quote(utf8, safe='')}"


# ---------------------------------------------------------------------------
# demo 台词库匹配（DESIGN §7.4）
# ---------------------------------------------------------------------------
def match_line_cycle(text: str, bank: tuple[str, ...]) -> tuple[int, int] | None:
    """若 text 可拆成台词库中从某 offset 起循环的连续 k 条（直接拼接、不插空格），返回 (offset, k)。"""
    for offset in range(len(bank)):
        pos = 0
        k = 0
        while pos < len(text):
            line = bank[(offset + k) % len(bank)]
            if not text.startswith(line, pos):
                break
            pos += len(line)
            k += 1
        if pos == len(text) and k >= 1:
            return offset, k
    return None


def all_json_keys(obj: Any) -> set[str]:
    keys: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                keys.add(k)
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(obj)
    return keys
