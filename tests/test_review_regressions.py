"""评审问题回归测试（轮次 1）：R-01 / R-03 / R-07。

对应：`.agent-runs/2026-12-23/task-001/review-report.md` R-01（merge_segments 越界分段）、
R-03（/api/* JSON 响应 Content-Type 带 charset）、R-07（/api 前缀边界，`/apifoo` 不再按 API 处理）。
契约依据：`docs/API.md` §0（JSON 统一为 `application/json; charset=utf-8`；`/api/*` 未知路径返回 JSON 404 统一错误体；
非 `/api/` 未知路径按静态站点处理为 404 纯文本；`/api/*` 响应带 `Cache-Control: no-store`）、
§3.10（导出 5 格式 Content-Type 表）、§4（静态资源）；`docs/DESIGN.md` §6.5（时间轴合并规则：`end <= duration_sec`、2 位小数）。
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.engines import registry
from app.engines.base import EngineStatus, RawSegment, TranscribeResult
from app.main import create_app
from app.services.pipeline import merge_segments
from cs_helpers import (
    EXPORT_CONTENT_TYPES,
    assert_error,
    assert_job_detail_shape,
    assert_segments_consistent,
    assert_validation_error,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)

# API.md §0：JSON 响应 `application/json; charset=utf-8`
JSON_CT = "application/json; charset=utf-8"
EXPORT_FORMATS = ["txt", "srt", "md", "docx", "json"]
MERGE_ITEM_KEYS = {"idx", "start_ms", "end_ms", "speaker_id", "text"}


# ---------------------------------------------------------------------------
# R-01（单元级）：merge_segments 丢弃越界分段并保证 0 <= start < end <= duration_sec
# ---------------------------------------------------------------------------
def _assert_merge_invariants(items: list[dict], duration_ms: int) -> None:
    """输出阶段不变量：idx 连续、ms 为 10 的倍数（0.01 s 刻度）、严格落在 `[0, duration_sec]` 内。"""
    duration_sec = duration_ms / 1000.0
    assert [it["idx"] for it in items] == list(range(len(items))), f"idx 应从 0 连续：{items!r}"
    for it in items:
        assert set(it.keys()) == MERGE_ITEM_KEYS, f"合并项字段集合不符：{it!r}"
        start_ms, end_ms = it["start_ms"], it["end_ms"]
        assert isinstance(start_ms, int) and not isinstance(start_ms, bool), it
        assert isinstance(end_ms, int) and not isinstance(end_ms, bool), it
        assert start_ms % 10 == 0 and end_ms % 10 == 0, f"start_ms/end_ms 应为 10 的倍数（0.01 s 刻度）：{it!r}"
        assert end_ms > start_ms, f"end_ms 必须大于 start_ms：{it!r}"
        start, end = start_ms / 1000.0, end_ms / 1000.0
        assert 0.0 <= start < end <= duration_sec, f"分段越界：{it!r}（时长 {duration_sec}s）"
        assert round(start, 2) == start and round(end, 2) == end, f"start/end 应恰为 2 位小数：{it!r}"
        assert isinstance(it["speaker_id"], str) and it["speaker_id"]
        assert isinstance(it["text"], str) and it["text"].strip()


def test_merge_segments_drops_out_of_range_and_keeps_valid():
    """混合输入（时长 10.0 s）：起点越界丢弃、跨尾钳制、近尾 2 位小数放不下丢弃、正常段保留。"""
    raw = [
        RawSegment(15.0, 19.0, "起点超出时长", 0, "spk0"),
        RawSegment(9.8, 13.0, "跨尾段", 0, "spk0"),
        RawSegment(9.999, 11.0, "近尾段", 1, "spk1"),
        RawSegment(1.0, 2.0, "正常段", 0, "spk0"),
    ]
    out = merge_segments(raw, 10000, "dual")
    _assert_merge_invariants(out, 10000)
    assert out == [
        {"idx": 0, "start_ms": 1000, "end_ms": 2000, "speaker_id": "spk0", "text": "正常段"},
        {"idx": 1, "start_ms": 9800, "end_ms": 10000, "speaker_id": "spk0", "text": "跨尾段"},
    ], f"越界段应被丢弃、正常段保留且跨尾段钳到 10.0 s：{out!r}"


@pytest.mark.parametrize(
    "duration_ms,raw",
    [
        pytest.param(10000, [RawSegment(10.0, 12.0, "起点等于时长", 0, "spk0")], id="start-equals-duration"),
        pytest.param(10000, [RawSegment(15.0, 19.0, "起点超过时长", 0, "spk0")], id="start-beyond-duration"),
        pytest.param(10000, [RawSegment(9.999, 11.0, "起点距末尾 1ms", 0, "spk0")], id="start-1ms-before-end"),
        pytest.param(10000, [RawSegment(9.996, 10.0, "起点距末尾 4ms", 0, "spk0")], id="start-4ms-before-end"),
        pytest.param(10000, [RawSegment(9.994, 10.0, "起点距末尾 6ms", 0, "spk0")], id="start-6ms-before-end"),
        pytest.param(1239, [RawSegment(1.230, 1.239, "非整百分秒时长", 0, "spk0")], id="duration-1.239s"),
        pytest.param(0, [RawSegment(0.0, 1.0, "零时长音频", 0, "spk0")], id="zero-duration"),
        pytest.param(10000, [], id="empty-input"),
    ],
)
def test_merge_segments_boundary_invariants(duration_ms, raw):
    """边界输入只断言契约不变量：任何输出都必须严格落在 0 <= start < end <= duration_sec（2 位小数）。"""
    out = merge_segments(raw, duration_ms, "mono")
    _assert_merge_invariants(out, duration_ms)


@pytest.mark.parametrize("start,end", [(10.0, 12.0), (15.0, 19.0), (12.5, 11.0)])
def test_merge_segments_start_at_or_beyond_duration_yields_nothing(start, end):
    """起点 >= 时长时不存在合法的 2 位小数非空区间（契约蕴含输出为空）。"""
    assert merge_segments([RawSegment(start, end, "越界段", 0, "spk0")], 10000, "dual") == []


# ---------------------------------------------------------------------------
# R-01（管线级）：stub 引擎返回混合「正常段 + 越界段」→ 任务完成且详情分段全部合法
# ---------------------------------------------------------------------------
class _CloudStubEngine:
    """替代 cloud 引擎（不访问网络、不做真实转写），原样返回预设分段（含越界段）。"""

    name = "cloud"

    def __init__(self, segments: list[RawSegment]) -> None:
        self._segments = list(segments)
        self.calls: list[object] = []

    def status(self, settings):  # noqa: ANN001 - 与 ASREngine Protocol 对齐
        return EngineStatus(available=True, reason=None, message="云端 ASR 已配置（回归 stub）", hint=None)

    def transcribe(self, request, progress_cb=None):  # noqa: ANN001
        self.calls.append(request)
        if progress_cb is not None:
            progress_cb(50)
            progress_cb(100)
        return TranscribeResult(engine="cloud", language="zh", segments=list(self._segments))


def test_pipeline_drops_out_of_range_segments_from_engine(client, monkeypatch):
    """2.0 s 双声道 WAV + cloud stub：越界起点段与 2 位小数放不下的近尾段不落库，正常段与跨尾段保留。"""
    duration_sec = 2.0
    stub = _CloudStubEngine(
        [
            RawSegment(duration_sec + 5.0, duration_sec + 9.0, "越界段：起点超出时长", 0, "spk0"),
            RawSegment(duration_sec - 0.2, duration_sec + 3.0, "跨尾段：终点钳到时长", 0, "spk0"),
            RawSegment(duration_sec - 0.001, duration_sec + 1.0, "极近尾段：两位小数放不下", 1, "spk1"),
            RawSegment(0.2, 0.9, "正常段A：坐席开场", 0, "spk0"),
            RawSegment(1.0, 1.6, "正常段B：客户回应", 1, "spk1"),
        ]
    )
    real_get_engine = registry.get_engine

    def patched_get_engine(name: str):
        if name == "cloud":
            return stub
        return real_get_engine(name)

    monkeypatch.setattr(registry, "get_engine", patched_get_engine)

    created, detail = upload_and_wait(
        client,
        synth_wav(duration_sec, 2, 16000),
        "review_r01_dual.wav",
        engine="cloud",
        language="zh",
        timeout=30.0,
    )
    assert created["engine_requested"] == "cloud"
    assert len(stub.calls) == 1, "管线应且仅应调用一次 stub 引擎"

    assert detail["status"] == "completed", f"任务应完成：{detail.get('error_code')} {detail.get('error_message')}"
    assert detail["engine_used"] == "cloud" and detail["is_demo"] is False
    assert detail["duration_ms"] == 2000 and detail["channels"] == 2 and detail["audio_mode"] == "dual"
    assert_job_detail_shape(detail)

    segments = detail["segments"]
    texts = [seg["text"] for seg in segments]
    assert "越界段：起点超出时长" not in texts, f"起点超出时长的分段不得出现在详情中：{texts!r}"
    assert "极近尾段：两位小数放不下" not in texts, f"2 位小数下放不进时长的分段不得出现在详情中：{texts!r}"
    assert "正常段A：坐席开场" in texts and "正常段B：客户回应" in texts, f"正常分段应保留：{texts!r}"
    assert "跨尾段：终点钳到时长" in texts, f"跨越末尾的分段应钳到时长后保留：{texts!r}"

    duration = detail["duration_ms"] / 1000.0
    assert duration == duration_sec
    for seg in segments:
        assert 0.0 <= seg["start"] < seg["end"] <= duration, f"分段越界：{seg!r}（时长 {duration}s）"
        assert round(seg["start"], 2) == seg["start"] and round(seg["end"], 2) == seg["end"], seg
        assert seg["text"].strip(), seg
    crossed = next(seg for seg in segments if seg["text"] == "跨尾段：终点钳到时长")
    assert crossed["start"] == 1.8 and crossed["end"] == duration, f"跨尾段应钳到 2.0 s：{crossed!r}"

    # 复用既有分段一致性断言（index 连续、说话人/频道映射、end <= duration、计数一致）
    assert_segments_consistent(detail)


# ---------------------------------------------------------------------------
# R-03：/api/* JSON 响应 Content-Type 统一为 application/json; charset=utf-8；导出头不变
# ---------------------------------------------------------------------------
def test_api_json_responses_carry_utf8_charset(client):
    """成功响应（200/202）与统一错误体（404/405/422/500）均为 application/json; charset=utf-8（API §0）。"""
    # 成功响应
    for path in ("/api/health", "/api/settings", "/api/jobs", "/api/stats"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}: {resp.text[:200]}"
        assert resp.headers.get("content-type") == JSON_CT, f"{path} Content-Type={resp.headers.get('content-type')!r}"
        assert resp.headers.get("cache-control") == "no-store", f"{path} 应保持 Cache-Control: no-store"

    # 404：未知 API 路径
    resp = client.get("/api/nope")
    assert_error(resp, 404, "NOT_FOUND", "接口不存在")
    assert resp.headers.get("content-type") == JSON_CT

    # 404：不存在的任务
    resp = client.get("/api/jobs/" + "0" * 32)
    assert_error(resp, 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    assert resp.headers.get("content-type") == JSON_CT

    # 405：方法不允许
    resp = client.delete("/api/health")
    assert_error(resp, 405, "METHOD_NOT_ALLOWED")
    assert resp.headers.get("content-type") == JSON_CT

    # 422：业务校验失败（统一错误体）
    resp = client.put("/api/settings", json={"language": "fr"})
    assert_validation_error(resp, field="language")
    assert resp.headers.get("content-type") == JSON_CT

    # 422：请求体类型校验失败（RequestValidationError 路径）
    resp = client.put("/api/settings", json=["not", "an", "object"])
    assert_validation_error(resp)
    assert resp.headers.get("content-type") == JSON_CT


def test_unhandled_exception_500_response_carries_utf8_charset(tmp_path, monkeypatch):
    """未捕获异常 → 500 统一错误体，同样为 application/json; charset=utf-8（不泄漏异常细节）。"""
    from app.services import job_service

    def boom(*args, **kwargs):
        raise RuntimeError("regression-r03-boom")

    data_dir = tmp_path / "data"
    with TestClient(create_app(data_dir), raise_server_exceptions=False) as fresh:
        monkeypatch.setattr(job_service, "list_jobs", boom)
        resp = fresh.get("/api/jobs")
        assert resp.status_code == 500
        assert resp.headers.get("content-type") == JSON_CT, f"500 Content-Type={resp.headers.get('content-type')!r}"
        assert resp.json() == {
            "error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误，请稍后重试", "details": None}
        }
        assert resp.headers.get("cache-control") == "no-store"
        assert "regression-r03-boom" not in resp.text and "Traceback" not in resp.text

        monkeypatch.undo()
        ok = fresh.get("/api/jobs")
        assert ok.status_code == 200 and ok.headers.get("content-type") == JSON_CT


def test_export_content_types_match_api_contract(client):
    """导出 5 格式 Content-Type 与 API §3.10 表逐字一致（不因 R-03 改为 JSONResponse 而改变）。"""
    resp = upload_job(client, synth_wav(1.0, 1, 16000), "review_r03_export.wav")
    assert resp.status_code == 202, resp.text[:200]
    assert resp.headers.get("content-type") == JSON_CT, f"202 上传响应 Content-Type={resp.headers.get('content-type')!r}"
    created = resp.json()
    detail = wait_terminal(client, created["id"])
    assert detail["status"] == "completed", f"前置任务应完成：{detail.get('error_code')}"

    for fmt in EXPORT_FORMATS:
        exp = client.get(f"/api/jobs/{created['id']}/export", params={"format": fmt})
        assert exp.status_code == 200, f"{fmt} 导出 -> {exp.status_code}: {exp.text[:200]}"
        actual = exp.headers.get("content-type", "")
        assert actual.lower() == EXPORT_CONTENT_TYPES[fmt].lower(), (
            f"{fmt} 导出 Content-Type 应为 API §3.10 的 {EXPORT_CONTENT_TYPES[fmt]!r}，实际 {actual!r}"
        )
        assert exp.headers.get("cache-control") == "no-store", f"{fmt} 导出应带 Cache-Control: no-store"
        assert "attachment" in exp.headers.get("content-disposition", ""), f"{fmt} 导出应有 Content-Disposition"


# ---------------------------------------------------------------------------
# R-07：仅 `/api` 精确或 `/api/` 前缀视为 API；`/apifoo` 按非 API 静态路径处理
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/apifoo", "/apifoo/bar", "/apifoo/"])
def test_non_api_prefix_paths_are_plain_404_not_json(client, path):
    """`/apifoo*` 不是 `/api/*`：404 纯文本，不是 JSON 统一错误体，也不套用 API 的 no-store。"""
    resp = client.get(path)
    assert resp.status_code == 404, f"{path} 应 404，实际 {resp.status_code}"
    ctype = resp.headers.get("content-type", "").lower()
    assert "application/json" not in ctype, f"{path} 不应返回 JSON Content-Type：{ctype!r}"
    try:
        body = resp.json()
    except ValueError:
        body = None
    assert not (isinstance(body, dict) and "error" in body), f"{path} 不应返回统一错误体：{resp.text[:200]!r}"
    assert '"error"' not in resp.text and "接口不存在" not in resp.text
    assert resp.headers.get("cache-control") != "no-store", f"{path} 属静态路径，不应被加 API 的 no-store"


@pytest.mark.parametrize("path", ["/api", "/api/", "/api/nope"])
def test_api_prefixed_paths_remain_json_404(client, path):
    """真正的 `/api` 边界（精确 `/api`、`/api/`、`/api/...`）仍为 JSON 404 NOT_FOUND + no-store。"""
    resp = client.get(path)
    err = assert_error(resp, 404, "NOT_FOUND", "接口不存在")
    assert err["details"] is None
    assert resp.headers.get("content-type") == JSON_CT
    assert resp.headers.get("cache-control") == "no-store"
    assert "<html" not in resp.text.lower()


def test_api_health_unaffected_by_prefix_boundary(client):
    """`/api/health` 行为不受 R-07 修改影响：200 JSON + charset + no-store。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert resp.headers.get("content-type") == JSON_CT
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.json()["status"] == "ok"
