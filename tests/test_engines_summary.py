"""引擎解析、云端 ASR / LLM 摘要（httpx MockTransport stub 层）与摘要回退契约测试。

对应：API.md §2.3 / §3.10 / §3.1，DESIGN.md §6.4 / §6.5 / §7.2 / §7.3 / §7.6 / §7.7 / §8.2 / §9.3 / §11。
全程不访问网络：通过 monkeypatch `httpx.Client` 注入 `httpx.MockTransport`（README 禁止真实 API Key，均用 `sk-test-...` 假值）。
"""

from __future__ import annotations

import io
import json
import logging
from email.parser import BytesParser
from email.policy import default as email_policy
from typing import Any, Callable

import httpx
import pytest
from docx import Document

from cs_helpers import (
    DEMO_DOCX_TEXT,
    DEMO_JSON_NOTICE,
    DEMO_MD_LINE,
    DEMO_SRT_TEXT,
    DEMO_TXT_LINE,
    EXPORT_CONTENT_TYPES,
    assert_completed_demo,
    assert_error,
    assert_iso_z,
    assert_job_detail_shape,
    assert_llm_summary,
    assert_no_secret,
    assert_no_secret_in_text,
    assert_rule_summary,
    assert_segments_consistent,
    expected_srt_ts,
    expected_txt_ts,
    synth_wav,
    upload_and_wait,
    upload_job,
    wav_params,
    wait_terminal,
)

CLOUD_KEY = "sk-test-cloud-asr-1234567890abcd"
LLM_KEY = "sk-test-llm-summary-0987654321wxyz"
LLM_MODEL = "stub-llm"
CLOUD_MODEL = "whisper-stub"
CLOUD_BASE = "https://asr.example.test/v1"
LLM_BASE = "https://llm.example.test/v1"
SECRETS = [CLOUD_KEY, LLM_KEY]


# ---------------------------------------------------------------------------
# httpx MockTransport 注入
# ---------------------------------------------------------------------------
@pytest.fixture
def stub_http(monkeypatch):
    real_client = httpx.Client
    state: dict[str, Any] = {"handler": None, "calls": []}

    def fake_client(*args, **kwargs):
        if state["handler"] is None:  # pragma: no cover - 使用错误
            raise AssertionError("stub_http: handler 未设置")
        kwargs.pop("transport", None)

        def handler(request: httpx.Request) -> httpx.Response:
            state["calls"].append(request)
            return state["handler"](request)

        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", fake_client)
    return state


def _configure_cloud(client, *, key: str = CLOUD_KEY, base: str = CLOUD_BASE, model: str = CLOUD_MODEL) -> None:
    resp = client.put(
        "/api/settings",
        json={"cloud_asr": {"base_url": base + "/", "model": model, "api_key": key}},
    )
    assert resp.status_code == 200, resp.text
    assert_no_secret(resp, SECRETS)


def _configure_llm(client, *, enabled: bool = True, key: str | None = LLM_KEY, base: str = LLM_BASE, model: str = LLM_MODEL) -> None:
    payload: dict[str, Any] = {"enabled": enabled, "base_url": base, "model": model}
    if key is not None:
        payload["api_key"] = key
    resp = client.put("/api/settings", json={"llm": payload})
    assert resp.status_code == 200, resp.text
    assert_no_secret(resp, SECRETS)


def _parse_multipart(request: httpx.Request) -> tuple[dict[str, str], dict[str, tuple[str, bytes, str]]]:
    ctype = request.headers.get("content-type", "")
    assert ctype.startswith("multipart/form-data"), f"云端 ASR 应以 multipart/form-data 上传：{ctype!r}"
    raw = b"Content-Type: " + ctype.encode("latin-1") + b"\r\nMIME-Version: 1.0\r\n\r\n" + request.content
    msg = BytesParser(policy=email_policy).parsebytes(raw)
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes, str]] = {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename is not None:
            files[name] = (filename, payload, part.get_content_type())
        else:
            fields[name] = payload.decode("utf-8")
    return fields, files


def _asr_json(segments: list[dict[str, Any]], language: str = "zh") -> httpx.Response:
    return httpx.Response(200, json={"language": language, "segments": segments})


class Router:
    """按路径分发 stub：/audio/transcriptions → asr_fn，/chat/completions → llm_fn。"""

    def __init__(self, asr_fn: Callable[[httpx.Request, int], httpx.Response], llm_fn: Callable[[httpx.Request, int], httpx.Response] | None = None):
        self.asr_fn = asr_fn
        self.llm_fn = llm_fn
        self.asr_calls: list[httpx.Request] = []
        self.llm_calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/audio/transcriptions"):
            self.asr_calls.append(request)
            return self.asr_fn(request, len(self.asr_calls))
        if path.endswith("/chat/completions"):
            assert self.llm_fn is not None, "测试未预期 LLM 调用"
            self.llm_calls.append(request)
            return self.llm_fn(request, len(self.llm_calls))
        raise AssertionError(f"stub 收到未预期的请求：{request.method} {request.url}")


# ---------------------------------------------------------------------------
# 显式引擎不可用 → ENGINE_UNAVAILABLE（不回退 demo）
# ---------------------------------------------------------------------------
def test_local_unavailable_explicit_default_engine_fails_without_demo_fallback(client):
    health = client.get("/api/health").json()
    local = health["engines"]["local"]
    if local["available"]:
        pytest.skip("环境已安装可用的 faster-whisper，无法构造 local 不可用场景")
    assert local["reason"] in ("NOT_INSTALLED", "MODEL_MISSING")

    assert client.put("/api/settings", json={"default_engine": "local"}).status_code == 200
    resp = upload_job(client, synth_wav(2.0, 1, 16000), "local_only.wav")
    assert resp.status_code == 202
    created = resp.json()
    assert created["engine_requested"] == "local"

    detail = wait_terminal(client, created["id"])
    assert_job_detail_shape(detail)
    assert detail["status"] == "failed" and detail["stage"] == "failed"
    assert detail["error_code"] == "ENGINE_UNAVAILABLE"
    expected_message = f"{local['message']}。{local['hint']}" if local["hint"] else local["message"]
    assert detail["error_message"] == expected_message
    assert detail["engine_requested"] == "local"
    assert detail["engine_used"] == "local"  # §7.3：失败后仍保留已选引擎
    assert detail["is_demo"] is False  # 显式不可用不得静默回退 demo
    assert detail["segments"] == [] and detail["speakers"] == [] and detail["summary"] is None
    assert detail["language"] is None and detail["progress"] < 100

    # 重试保留 engine_requested 并再次因同一原因失败
    retry = client.post(f"/api/jobs/{created['id']}/retry")
    assert retry.status_code == 202
    retry_body = retry.json()
    assert retry_body["status"] == "queued" and retry_body["engine_requested"] == "local"
    assert retry_body["stage_message"] == "已重新排队"
    again = wait_terminal(client, created["id"])
    assert again["status"] == "failed" and again["error_code"] == "ENGINE_UNAVAILABLE"
    assert again["engine_used"] == "local" and again["is_demo"] is False


def test_explicit_cloud_unconfigured_engine_unavailable(client):
    health = client.get("/api/health").json()
    cloud = health["engines"]["cloud"]
    assert cloud["available"] is False and cloud["reason"] == "NOT_CONFIGURED"

    resp = upload_job(client, synth_wav(2.0, 1, 16000), "cloud_explicit.wav", engine="cloud")
    assert resp.status_code == 202
    assert resp.json()["engine_requested"] == "cloud"
    detail = wait_terminal(client, resp.json()["id"])
    assert detail["status"] == "failed"
    assert detail["error_code"] == "ENGINE_UNAVAILABLE"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False
    expected = f"{cloud['message']}。{cloud['hint']}" if cloud["hint"] else cloud["message"]
    assert detail["error_message"] == expected
    assert "尚未配置" in detail["error_message"]


# ---------------------------------------------------------------------------
# 云端 ASR stub：成功路径 + 转码产物 + 非 demo 导出
# ---------------------------------------------------------------------------
def test_cloud_asr_stub_success_transcoded_uploads_and_non_demo_exports(client, stub_http, caplog):
    caplog.set_level(logging.DEBUG)
    health = client.get("/api/health").json()
    if health["engines"]["local"]["available"]:
        pytest.skip("环境已安装可用的 faster-whisper，auto 将优先选 local，无法验证 auto→cloud")

    _configure_cloud(client)
    health = client.get("/api/health").json()
    assert health["engines"]["cloud"]["available"] is True
    assert health["engines"]["cloud"]["reason"] is None
    assert health["engines"]["cloud"]["base_url"] == CLOUD_BASE
    assert health["engines"]["cloud"]["model"] == CLOUD_MODEL
    assert f"{CLOUD_BASE}，模型 {CLOUD_MODEL}" in health["engines"]["cloud"]["message"]
    assert health["auto_engine"] == "cloud" and health["demo_mode"] is False

    seen_asr: list[dict[str, Any]] = []

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        fields, files = _parse_multipart(request)
        filename, wav_bytes, content_type = files["file"]
        params = wav_params(wav_bytes)
        seen_asr.append(
            {
                "url": str(request.url),
                "headers": dict(request.headers),
                "fields": fields,
                "filename": filename,
                "content_type": content_type,
                "wav_params": params,
                "wav_bytes": wav_bytes,
            }
        )
        if call_no == 1:
            return _asr_json(
                [
                    {"start": 0.0, "end": 2.0, "text": "您好，这里是云端坐席。"},
                    {"start": 2.5, "end": 4.0, "text": "已为您登记回访。"},
                ]
            )
        return _asr_json([{"start": 0.5, "end": 1.5, "text": "我的宽带昨天断网了。"}])

    router = Router(asr_fn)
    stub_http["handler"] = router

    wav = synth_wav(6.0, 2, 16000)
    resp = upload_job(client, wav, "cloud_call.wav", title="云端通话", language="zh")
    assert resp.status_code == 202
    created = resp.json()
    assert created["engine_requested"] == "auto"
    detail = wait_terminal(client, created["id"])
    assert_job_detail_shape(detail)
    assert detail["status"] == "completed"
    assert detail["engine_requested"] == "auto"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False
    assert detail["language"] == "zh"
    assert detail["duration_ms"] == 6000 and detail["channels"] == 2 and detail["audio_mode"] == "dual"
    assert detail["error_code"] is None and detail["error_message"] is None

    # 双声道各调用一次云端 ASR
    assert len(router.asr_calls) == 2 and len(seen_asr) == 2
    for i, seen in enumerate(seen_asr):
        assert seen["url"] == f"{CLOUD_BASE}/audio/transcriptions"
        assert seen["headers"]["authorization"] == f"Bearer {CLOUD_KEY}"
        assert seen["fields"]["model"] == CLOUD_MODEL
        assert seen["fields"]["response_format"] == "verbose_json"
        assert seen["fields"]["language"] == "zh"
        assert seen["filename"] == "audio.wav"
        assert seen["content_type"] == "audio/wav"
        # 转码产物：16 kHz 单声道 pcm_s16le WAV（DESIGN §6.4）
        assert seen["wav_params"] == {"channels": 1, "sample_width": 2, "rate": 16000, "frames": 6 * 16000}
    assert seen_asr[0]["wav_bytes"] != seen_asr[1]["wav_bytes"], "ch0/ch1 应来自不同声道"

    # 返回分段：按 (start, channel, end) 合并排序（DESIGN §6.5）
    segments = detail["segments"]
    assert [(s["index"], s["start"], s["end"], s["speaker_id"], s["channel"], s["role"], s["text"]) for s in segments] == [
        (0, 0.0, 2.0, "spk0", 0, "agent", "您好，这里是云端坐席。"),
        (1, 0.5, 1.5, "spk1", 1, "customer", "我的宽带昨天断网了。"),
        (2, 2.5, 4.0, "spk0", 0, "agent", "已为您登记回访。"),
    ]
    assert_segments_consistent(detail)
    assert [(s["speaker_id"], s["name"], s["role"], s["channel"], s["segment_count"]) for s in detail["speakers"]] == [
        ("spk0", "坐席", "agent", 0, 2),
        ("spk1", "客户", "customer", 1, 1),
    ]
    # 摘要：LLM 未配置 → 规则摘要，无 fallback_reason / model
    assert_rule_summary(detail["summary"], detail, fallback=False)
    assert detail["summary"]["keywords"] == ["宽带", "回访"]
    assert detail["summary"]["summary"].startswith("本次通话时长 00:06，共 3 段发言（坐席 2 段 / 客户 1 段）")

    # 搜索可命中云端转写文本
    hits = client.get("/api/jobs", params={"q": "断网"}).json()
    assert [it["id"] for it in hits["items"]] == [detail["id"]]

    # 非 demo 导出：不得出现任何演示标注（DESIGN §11）
    job_id = detail["id"]
    exports = {fmt: client.get(f"/api/jobs/{job_id}/export", params={"format": fmt}) for fmt in ("txt", "srt", "md", "docx", "json")}
    for fmt, r in exports.items():
        assert r.status_code == 200, f"{fmt}: {r.status_code}"
        assert r.headers["content-type"].lower() == EXPORT_CONTENT_TYPES[fmt].lower()
        assert_no_secret(r, SECRETS, f"导出 {fmt}")

    txt = exports["txt"].content.decode("utf-8")
    assert DEMO_TXT_LINE not in txt and "演示引擎" not in txt
    assert "引擎：cloud（云端 ASR）" in txt
    assert "[00:00] 坐席：您好，这里是云端坐席。" in txt
    assert "[00:02] 坐席：已为您登记回访。" in txt

    srt = exports["srt"].content.decode("utf-8")
    blocks = srt.strip("\n").split("\n\n")
    assert DEMO_SRT_TEXT not in srt
    assert len(blocks) == 3, "非 demo 任务没有提示 cue，首条 cue 序号为 1"
    assert blocks[0] == "1\n00:00:00,000 --> 00:00:02,000\n坐席：您好，这里是云端坐席。"
    assert blocks[1].split("\n")[1] == f"{expected_srt_ts(0.5)} --> {expected_srt_ts(1.5)}"
    assert blocks[2].split("\n")[0] == "3"

    md = exports["md"].content.decode("utf-8")
    assert DEMO_MD_LINE not in md and "⚠️" not in md and "演示数据" not in md
    assert "# 云端通话" in md
    assert "| 引擎 | cloud（云端 ASR） |" in md
    assert "| 摘要来源 | 规则摘要 |" in md
    assert "| 声道 | 2 声道（双声道） |" in md

    doc = Document(io.BytesIO(exports["docx"].content))
    doc_text = "\n".join(p.text for p in doc.paragraphs)
    assert DEMO_DOCX_TEXT not in doc_text and "演示数据" not in doc_text
    assert doc.paragraphs[0].text == "云端通话" and doc.paragraphs[0].style.name == "Title"
    assert doc.paragraphs[1].text == "原始文件：cloud_call.wav"  # 非 demo 无第 2 段提示，紧跟元信息
    assert "引擎：cloud（云端 ASR）" in doc_text

    body = exports["json"].json()
    assert body["notice"] is None
    assert body["job"] == detail
    assert body["job"]["summary"]["source"] == "rule"

    # 其它响应也不得泄漏 Key / 转写正文不得进日志
    for r in (
        client.get("/api/settings"),
        client.get("/api/health"),
        client.get(f"/api/jobs/{job_id}"),
        client.get("/api/jobs"),
        client.get("/api/stats"),
    ):
        assert_no_secret(r, SECRETS)
    assert_no_secret_in_text(caplog.text, SECRETS, "日志")
    for seg in detail["segments"]:
        assert seg["text"] not in caplog.text, "日志不得记录转写正文（DESIGN §10.7）"
    for kp in detail["summary"]["key_points"]:
        assert kp not in caplog.text, "日志不得记录摘要正文"


def test_cloud_asr_text_only_response_single_segment(client, stub_http):
    """云端响应无 segments 仅返回 text → 生成单段 (0, 时长, text)；language 取响应字段缺失则 auto（DESIGN §7.6）。"""
    _configure_cloud(client)

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        fields, _files = _parse_multipart(request)
        assert "language" not in fields, "language=auto 时不应附带 language 字段"
        return httpx.Response(200, json={"text": "整段文本内容。"})

    router = Router(asr_fn)
    stub_http["handler"] = router

    _created, detail = upload_and_wait(client, synth_wav(3.0, 1, 16000), "text_only.wav", title="纯文本响应")
    assert detail["status"] == "completed"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False
    assert detail["language"] == "auto"
    assert [(s["start"], s["end"], s["speaker_id"], s["channel"], s["text"]) for s in detail["segments"]] == [
        (0.0, 3.0, "spk0", 0, "整段文本内容。")
    ]
    assert detail["summary"]["source"] == "rule"
    assert len(router.asr_calls) == 1


# ---------------------------------------------------------------------------
# 云端 ASR 失败 / 超时：不泄漏 Key，任务 failed，可用重试恢复
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("mode", ["http_401", "timeout"])
def test_cloud_asr_failure_no_key_leak_and_retry_succeeds(client, stub_http, caplog, mode):
    caplog.set_level(logging.DEBUG)
    _configure_cloud(client)
    state = {"fail": True}

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        if state["fail"]:
            if mode == "http_401":
                # 响应体故意回显 Key 与换行，验证实现不会把它写进错误消息
                return httpx.Response(
                    401,
                    text=f"Incorrect API key provided: {CLOUD_KEY}.\nYou can find your API key at https://example.test/keys\n" + "x" * 400,
                )
            raise httpx.ReadTimeout("stub timeout", request=request)
        return _asr_json([{"start": 0.0, "end": 1.5, "text": "重试后转写成功。"}])

    router = Router(asr_fn)
    stub_http["handler"] = router

    resp = upload_job(client, synth_wav(3.0, 1, 16000), "cloud_fail.wav", title="云端失败")
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    detail = wait_terminal(client, job_id)
    assert_job_detail_shape(detail)
    assert detail["status"] == "failed" and detail["stage"] == "failed"
    assert detail["error_code"] == "CLOUD_ASR_ERROR"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False  # 已选引擎保留
    assert detail["engine_requested"] == "auto"
    message = detail["error_message"]
    assert isinstance(message, str) and message.strip()
    assert "云端 ASR 调用失败" in message
    assert len(message) <= 300 and "\n" not in message and "\r" not in message
    assert CLOUD_KEY not in message and CLOUD_KEY[:12] not in message
    assert "Bearer" not in message
    if mode == "http_401":
        assert "HTTP 401" in message
    else:
        assert "超时" in message
    assert detail["segments"] == [] and detail["speakers"] == [] and detail["summary"] is None

    # 详情 / 列表 / 日志均不含 Key
    assert_no_secret(client.get(f"/api/jobs/{job_id}"), SECRETS)
    assert_no_secret(client.get("/api/jobs"), SECRETS)
    assert_no_secret_in_text(caplog.text, SECRETS, "日志")

    # 失败任务可重试：修复 stub 后重试成功（retry 重新入队并重新解析引擎）
    state["fail"] = False
    retry = client.post(f"/api/jobs/{job_id}/retry")
    assert retry.status_code == 202
    retry_body = retry.json()
    assert retry_body["status"] == "queued" and retry_body["engine_requested"] == "auto"
    assert retry_body["error_code"] is None and retry_body["engine_used"] is None
    done = wait_terminal(client, job_id)
    assert done["status"] == "completed"
    assert done["engine_used"] == "cloud" and done["is_demo"] is False
    assert done["language"] == "zh"
    assert [s["text"] for s in done["segments"]] == ["重试后转写成功。"]
    assert done["summary"]["source"] == "rule"
    assert_no_secret(client.get(f"/api/jobs/{job_id}"), SECRETS)


# ---------------------------------------------------------------------------
# LLM 摘要：成功 / 未启用或未配置 / 失败回退
# ---------------------------------------------------------------------------
def test_llm_summary_success_with_stub_and_field_cleaning(client, stub_http, caplog):
    caplog.set_level(logging.DEBUG)
    health = client.get("/api/health").json()
    if health["engines"]["local"]["available"]:
        pytest.skip("环境已安装可用的 faster-whisper，无法验证 auto→cloud")
    _configure_cloud(client)
    _configure_llm(client)
    health = client.get("/api/health").json()
    assert health["llm"] == {"configured": True, "enabled": True, "summary_mode": "llm"}

    llm_content = (
        "以下是摘要结果：\n```json\n"
        + json.dumps(
            {
                "summary": "  客户来电反馈宽带断网，坐席已协助排查并建议重启路由器。  ",
                "key_points": ["  要点一  ", "", "   ", "要点二", "要点三", "要点四", "要点五", "要点六", "要点七"],
                "action_items": ["坐席：已派单", "坐席：回访", "客户：等待", "坐席：核对", "客户：确认", "坐席：第六条"],
                "keywords": ["宽带", "故障", "重启", "路由器", "上门", "回访", "退款", "账单", "第九个"],
                "explanation": "忽略该未要求字段",
            },
            ensure_ascii=False,
        )
        + "\n```\n感谢使用。"
    )

    llm_bodies: list[dict[str, Any]] = []

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        return _asr_json(
            [
                {"start": 0.0, "end": 1.2, "text": "本次通话咨询宽带故障。"},
                {"start": 1.4, "end": 2.6, "text": "坐席建议重启路由器。"},
            ]
        )

    def llm_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        assert str(request.url) == f"{LLM_BASE}/chat/completions"
        assert request.headers["authorization"] == f"Bearer {LLM_KEY}"
        assert request.headers["content-type"].startswith("application/json")
        payload = json.loads(request.content.decode("utf-8"))
        llm_bodies.append(payload)
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": llm_content}}]})

    router = Router(asr_fn, llm_fn)
    stub_http["handler"] = router

    _created, detail = upload_and_wait(client, synth_wav(4.0, 1, 16000), "llm_success.wav", title="AI 摘要成功")
    assert detail["status"] == "completed"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False

    # 单声道同说话人相邻段间隔 0.2s ≤ 0.5s 且合并后 2.6s ≤ 20s → 合并、直接拼接不插空格（DESIGN §6.5）
    assert [(s["start"], s["end"], s["speaker_id"], s["text"]) for s in detail["segments"]] == [
        (0.0, 2.6, "spk0", "本次通话咨询宽带故障。坐席建议重启路由器。")
    ]
    assert_segments_consistent(detail)

    # LLM 请求体（DESIGN §7.7.2）
    assert len(router.asr_calls) == 1 and len(router.llm_calls) == 1 and len(llm_bodies) == 1
    payload = llm_bodies[0]
    assert payload["model"] == LLM_MODEL
    assert payload["temperature"] == 0.2
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    system = payload["messages"][0]["content"]
    for field in ("summary", "key_points", "action_items", "keywords"):
        assert field in system
    assert "JSON" in system and "CallScribe" in system
    user = payload["messages"][1]["content"]
    assert user.startswith("通话时长：00:04\n说话人：说话人 1\n转写文本：\n")
    assert "[00:00] 说话人 1：本次通话咨询宽带故障。坐席建议重启路由器。" in user

    # 摘要结果：清洗后的 LLM 字段（截断 6 / 5 / 8，去空白、过滤空串）
    summary = detail["summary"]
    assert_llm_summary(summary, model=LLM_MODEL)
    assert summary["summary"] == "客户来电反馈宽带断网，坐席已协助排查并建议重启路由器。"
    assert summary["key_points"] == ["要点一", "要点二", "要点三", "要点四", "要点五", "要点六"]
    assert summary["action_items"] == ["坐席：已派单", "坐席：回访", "客户：等待", "坐席：核对", "客户：确认"]
    assert summary["keywords"] == ["宽带", "故障", "重启", "路由器", "上门", "回访", "退款", "账单"]

    # 统计：summary_llm 计数
    stats = client.get("/api/stats").json()
    assert stats["summary_llm"] == 1 and stats["summary_rule"] == 0

    # 导出反映 AI 摘要来源
    job_id = detail["id"]
    md = client.get(f"/api/jobs/{job_id}/export", params={"format": "md"}).content.decode("utf-8")
    assert "| 摘要来源 | AI 摘要 |" in md
    assert "- 要点一" in md and "- [ ] 坐席：已派单" in md
    assert "`宽带` `故障`" in md
    doc = Document(io.BytesIO(client.get(f"/api/jobs/{job_id}/export", params={"format": "docx"}).content))
    assert "摘要来源：AI 摘要" in [p.text for p in doc.paragraphs]
    body = client.get(f"/api/jobs/{job_id}/export", params={"format": "json"}).json()
    assert body["notice"] is None
    assert body["job"]["summary"]["source"] == "llm" and body["job"]["summary"]["model"] == LLM_MODEL
    assert "fallback_reason" not in body["job"]["summary"]
    txt = client.get(f"/api/jobs/{job_id}/export", params={"format": "txt"}).content.decode("utf-8")
    assert "引擎：cloud（云端 ASR）" in txt and DEMO_TXT_LINE not in txt
    srt = client.get(f"/api/jobs/{job_id}/export", params={"format": "srt"}).content.decode("utf-8")
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,600\n说话人 1：本次通话咨询宽带故障。坐席建议重启路由器。")
    assert DEMO_SRT_TEXT not in srt

    # 密钥不得出现在任何响应；摘要正文不得出现在列表/统计/健康/设置中
    for r in (
        client.get("/api/settings"),
        client.get("/api/health"),
        client.get(f"/api/jobs/{job_id}"),
        client.get("/api/jobs"),
        client.get("/api/stats"),
    ):
        assert_no_secret(r, SECRETS)
    for r in (client.get("/api/settings"), client.get("/api/health"), client.get("/api/jobs"), client.get("/api/stats")):
        assert "客户来电反馈宽带断网" not in r.text
        assert "要点一" not in r.text
    assert_no_secret_in_text(caplog.text, SECRETS, "日志")
    assert "客户来电反馈宽带断网" not in caplog.text
    assert "本次通话咨询宽带故障。" not in caplog.text


def test_llm_not_called_when_disabled_or_unconfigured(client, stub_http):
    _configure_cloud(client)

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        return _asr_json([{"start": 0.0, "end": 1.5, "text": "只想走规则摘要。"}])

    router = Router(asr_fn, lambda request, n: (_ for _ in ()).throw(AssertionError("不应调用 LLM")))
    stub_http["handler"] = router

    # 1) 已配置但未启用 → 规则摘要，无 fallback_reason，不调用 LLM
    _configure_llm(client, enabled=False)
    health = client.get("/api/health").json()
    assert health["llm"] == {"configured": True, "enabled": False, "summary_mode": "rule"}
    _created, detail = upload_and_wait(client, synth_wav(3.0, 1, 16000), "llm_disabled.wav", title="未启用")
    assert detail["status"] == "completed"
    assert detail["summary"]["source"] == "rule"
    assert "fallback_reason" not in detail["summary"] and "model" not in detail["summary"]
    assert_rule_summary(detail["summary"], detail, fallback=False)
    assert detail["summary"]["summary"].startswith("本次通话时长 00:03，共 1 段发言（说话人 1 1 段）")
    assert len(router.llm_calls) == 0

    # 2) 已启用但未配置 Key（api_key 为空）→ 规则摘要，无 fallback_reason，不调用 LLM
    _configure_llm(client, enabled=True, key="")
    health = client.get("/api/health").json()
    assert health["llm"] == {"configured": False, "enabled": True, "summary_mode": "rule"}
    _created, detail2 = upload_and_wait(client, synth_wav(3.0, 1, 16000), "llm_unconfigured.wav", title="未配置")
    assert detail2["status"] == "completed"
    assert detail2["summary"]["source"] == "rule"
    assert "fallback_reason" not in detail2["summary"] and "model" not in detail2["summary"]
    assert_rule_summary(detail2["summary"], detail2, fallback=False)
    assert len(router.llm_calls) == 0

    stats = client.get("/api/stats").json()
    assert stats["summary_rule"] == 2 and stats["summary_llm"] == 0


@pytest.mark.parametrize("mode", ["http_401", "bad_content", "timeout"])
def test_llm_failure_falls_back_to_rule_and_task_still_completed(client, stub_http, caplog, mode):
    caplog.set_level(logging.DEBUG)
    _configure_cloud(client)
    _configure_llm(client)
    assert client.get("/api/health").json()["llm"]["summary_mode"] == "llm"

    def asr_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        return _asr_json([{"start": 0.2, "end": 1.8, "text": "我想咨询宽带故障的处理进度。"}])

    def llm_fn(request: httpx.Request, call_no: int) -> httpx.Response:
        if mode == "http_401":
            return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {LLM_KEY}"}})
        if mode == "bad_content":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "抱歉，我无法生成摘要。这里不是 JSON。"}}]},
            )
        raise httpx.ReadTimeout("stub llm timeout", request=request)

    router = Router(asr_fn, llm_fn)
    stub_http["handler"] = router

    _created, detail = upload_and_wait(client, synth_wav(3.0, 1, 16000), "llm_fail.wav", title="回退测试")
    # 摘要失败不得使任务失败（DESIGN §7.7 / D6）
    assert detail["status"] == "completed" and detail["stage"] == "done" and detail["progress"] == 100
    assert detail["error_code"] is None and detail["error_message"] is None
    summary = detail["summary"]
    assert summary["source"] == "rule"
    assert "model" not in summary
    reason = summary["fallback_reason"]
    assert isinstance(reason, str) and reason.strip()
    assert reason.endswith("已回退规则摘要") and "AI 摘要" in reason
    if mode == "http_401":
        assert "401" in reason
    elif mode == "bad_content":
        assert "格式" in reason
        assert "抱歉" not in reason and "这里不是 JSON" not in reason
    else:
        assert "超时" in reason
    assert_rule_summary(summary, detail, fallback=True)
    assert len(router.llm_calls) == 1

    # 导出：回退来源标注 + 任务仍可导出；不含 Key
    job_id = detail["id"]
    md = client.get(f"/api/jobs/{job_id}/export", params={"format": "md"}).content.decode("utf-8")
    assert "| 摘要来源 | 规则摘要（AI 不可用已回退） |" in md
    assert DEMO_MD_LINE not in md
    doc = Document(io.BytesIO(client.get(f"/api/jobs/{job_id}/export", params={"format": "docx"}).content))
    assert "摘要来源：规则摘要（AI 不可用已回退）" in [p.text for p in doc.paragraphs]
    json_body = client.get(f"/api/jobs/{job_id}/export", params={"format": "json"}).json()
    assert json_body["notice"] is None
    assert json_body["job"]["summary"]["fallback_reason"] == reason
    for fmt in ("txt", "srt", "md", "docx", "json"):
        r = client.get(f"/api/jobs/{job_id}/export", params={"format": fmt})
        assert r.status_code == 200
        assert_no_secret(r, SECRETS, f"导出 {fmt}")
    assert_no_secret(client.get(f"/api/jobs/{job_id}"), SECRETS)
    assert_no_secret_in_text(caplog.text, SECRETS, "日志")
    assert "抱歉，我无法生成摘要" not in caplog.text

    stats = client.get("/api/stats").json()
    assert stats["summary_rule"] == 1 and stats["summary_llm"] == 0


# ---------------------------------------------------------------------------
# auto 解析矩阵（仅 health，无任务）
# ---------------------------------------------------------------------------
def test_auto_resolution_matrix(client):
    health = client.get("/api/health").json()
    if health["engines"]["local"]["available"]:
        pytest.skip("环境已安装可用的 faster-whisper，auto 恒选 local")
    assert health["auto_engine"] == "demo" and health["demo_mode"] is True

    # 仅填 base_url + model 但无 key → 仍未配置
    r = client.put("/api/settings", json={"cloud_asr": {"base_url": "https://asr.example.test/v1", "model": "m"}})
    assert r.status_code == 200
    health = client.get("/api/health").json()
    assert health["engines"]["cloud"]["available"] is False
    assert health["auto_engine"] == "demo" and health["demo_mode"] is True

    # 配齐 key → cloud 可用，auto 选 cloud
    r = client.put("/api/settings", json={"cloud_asr": {"api_key": CLOUD_KEY}})
    assert r.status_code == 200
    health = client.get("/api/health").json()
    assert health["engines"]["cloud"]["available"] is True and health["engines"]["cloud"]["reason"] is None
    assert health["auto_engine"] == "cloud" and health["demo_mode"] is False
    assert health["engines"]["cloud"]["base_url"] == "https://asr.example.test/v1"

    # 清空 key → 回到 demo
    r = client.put("/api/settings", json={"cloud_asr": {"api_key": ""}})
    assert r.status_code == 200
    health = client.get("/api/health").json()
    assert health["auto_engine"] == "demo" and health["demo_mode"] is True
    assert health["engines"]["cloud"]["available"] is False
