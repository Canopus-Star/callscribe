"""GET /api/health 契约测试（API.md §3.1 / DESIGN.md §8.3）。"""

from __future__ import annotations

import time

import httpx
import pytest

from cs_helpers import (
    HEALTH_KEYS,
    SETTINGS_KEYS,
    all_json_keys,
    assert_cache_no_store,
    assert_iso_z,
    assert_no_secret,
)


def test_health_structure_and_defaults(client, data_dir):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert_cache_no_store(resp)
    assert resp.headers["content-type"].split(";")[0].strip() == "application/json"

    body = resp.json()
    assert set(body.keys()) == HEALTH_KEYS
    assert body["status"] == "ok"
    assert body["app"] == "CallScribe"
    assert body["version"] == "0.1.0"
    assert body["api_version"] == "v1"
    assert_iso_z(body["server_time"], "server_time")
    assert body["data_dir"] == str(data_dir.resolve())

    ffmpeg = body["ffmpeg"]
    assert set(ffmpeg.keys()) == {"available", "source", "version", "path"}
    assert isinstance(ffmpeg["available"], bool)
    assert ffmpeg["source"] in ("imageio-ffmpeg", "none")
    if ffmpeg["available"]:
        assert ffmpeg["source"] == "imageio-ffmpeg"
        assert isinstance(ffmpeg["version"], str) and ffmpeg["version"]
        assert isinstance(ffmpeg["path"], str) and ffmpeg["path"]
    else:
        assert ffmpeg["source"] == "none" and ffmpeg["version"] is None and ffmpeg["path"] is None

    engines = body["engines"]
    assert set(engines.keys()) == {"local", "cloud", "demo"}
    local = engines["local"]
    assert set(local.keys()) == {"available", "reason", "message", "hint", "model"}
    assert isinstance(local["available"], bool)
    assert local["reason"] in (None, "NOT_INSTALLED", "MODEL_MISSING", "IMPORT_ERROR")
    assert isinstance(local["message"], str) and local["message"]
    assert local["hint"] is None or isinstance(local["hint"], str)
    assert local["model"] == "small"

    cloud = engines["cloud"]
    assert set(cloud.keys()) == {"available", "reason", "message", "hint", "base_url", "model"}
    assert cloud["available"] is False
    assert cloud["reason"] == "NOT_CONFIGURED"
    assert cloud["base_url"] == ""
    assert cloud["model"] == "whisper-1"
    assert "尚未配置" in cloud["message"]
    assert isinstance(cloud["hint"], str) and cloud["hint"]

    demo = engines["demo"]
    assert set(demo.keys()) == {"available", "reason", "message", "hint"}
    assert demo["available"] is True
    assert demo["reason"] is None
    assert demo["hint"] is None
    assert demo["message"] == "离线演示引擎可用（生成演示数据，非真实语音识别结果）"

    # auto 解析：local 不可用 + cloud 未配置 → demo（若环境意外装了可用 local 则按契约应为 local）
    assert body["auto_engine"] == ("local" if local["available"] else "demo")
    assert body["demo_mode"] is (body["auto_engine"] == "demo")

    llm = body["llm"]
    assert set(llm.keys()) == {"configured", "enabled", "summary_mode"}
    assert llm == {"configured": False, "enabled": False, "summary_mode": "rule"}

    queue = body["queue"]
    assert set(queue.keys()) == {"pending", "processing", "max_upload_mb"}
    assert queue == {"pending": 0, "processing": 0, "max_upload_mb": 200}

    # 响应中绝不出现 api_key 字段
    assert "api_key" not in all_json_keys(body)


def test_health_no_network_and_fast(client, monkeypatch):
    """health 不得发起任何网络请求，且 50 ms 内返回（API §3.1）。"""

    def _forbidden_client(*args, **kwargs):  # pragma: no cover - 被调用即失败
        raise AssertionError("GET /api/health 不得创建 HTTP 客户端（不得发起网络请求）")

    monkeypatch.setattr(httpx, "Client", _forbidden_client)

    timings: list[float] = []
    for _ in range(7):
        start = time.perf_counter()
        resp = client.get("/api/health")
        timings.append((time.perf_counter() - start) * 1000.0)
        assert resp.status_code == 200
    best = min(timings)
    # 预热后的最佳耗时（毫秒）；契约要求 < 50 ms
    assert best < 50.0, f"/api/health 最佳耗时 {best:.1f} ms 超过 50 ms（全部采样：{[round(t, 1) for t in timings]}）"


def test_health_independent_of_settings_shape(client):
    """health 的 engines 与 settings.engine_status 结构完全相同（API §1.4）。"""
    settings = client.get("/api/settings")
    assert settings.status_code == 200
    sbody = settings.json()
    assert set(sbody.keys()) == SETTINGS_KEYS
    health = client.get("/api/health").json()
    assert sbody["engine_status"] == health["engines"]


def test_health_reflects_settings_immediately(client):
    """设置保存后即时生效：cloud 可用性、auto_engine、demo_mode、llm、queue.max_upload_mb（API §3.3 / DESIGN §8.1）。"""
    health0 = client.get("/api/health").json()
    local_available = health0["engines"]["local"]["available"]
    cloud_key = "sk-test-health-1234567890abcd"
    llm_key = "sk-test-llm-health-0987654321"

    r = client.put(
        "/api/settings",
        json={
            "cloud_asr": {"base_url": "https://asr.example.test/v1/", "model": "whisper-stub", "api_key": cloud_key},
            "llm": {"enabled": True, "base_url": "https://llm.example.test/v1", "model": "stub-llm", "api_key": llm_key},
            "max_upload_mb": 50,
        },
    )
    assert r.status_code == 200, r.text
    assert_no_secret(r, [cloud_key, llm_key])

    resp = client.get("/api/health")
    assert resp.status_code == 200
    assert_no_secret(resp, [cloud_key, llm_key])
    h = resp.json()
    cloud = h["engines"]["cloud"]
    assert cloud["available"] is True and cloud["reason"] is None and cloud["hint"] is None
    assert cloud["base_url"] == "https://asr.example.test/v1"
    assert cloud["model"] == "whisper-stub"
    # auto 规则：local → cloud → demo
    assert h["auto_engine"] == ("local" if local_available else "cloud")
    assert h["demo_mode"] is (h["auto_engine"] == "demo")
    if not local_available:
        assert h["demo_mode"] is False
    assert h["llm"] == {"configured": True, "enabled": True, "summary_mode": "llm"}
    assert h["queue"]["max_upload_mb"] == 50

    # 关闭 AI 摘要 → summary_mode 回 rule（configured 仍为 true）
    r = client.put("/api/settings", json={"llm": {"enabled": False}})
    assert r.status_code == 200
    h = client.get("/api/health").json()
    assert h["llm"] == {"configured": True, "enabled": False, "summary_mode": "rule"}

    # 清除云端 Key → cloud 回到未配置；auto 回 demo（local 不可用时）
    r = client.put("/api/settings", json={"cloud_asr": {"api_key": ""}, "llm": {"api_key": ""}})
    assert r.status_code == 200
    h = client.get("/api/health").json()
    assert h["engines"]["cloud"]["available"] is False
    assert h["engines"]["cloud"]["reason"] == "NOT_CONFIGURED"
    assert h["llm"]["configured"] is False and h["llm"]["summary_mode"] == "rule"
    assert h["auto_engine"] == ("local" if local_available else "demo")


def test_health_ffmpeg_missing_still_200(client, monkeypatch):
    """ffmpeg 缺失时 health 仍返回 200，并在 ffmpeg 字段如实报告不可用（API §3.1）。"""
    import imageio_ffmpeg

    from app.services import audio as audio_service

    def _no_ffmpeg():
        raise RuntimeError("simulated missing imageio-ffmpeg binary")

    audio_service.reset_ffmpeg_cache()
    monkeypatch.setattr(imageio_ffmpeg, "get_ffmpeg_exe", _no_ffmpeg)
    try:
        resp = client.get("/api/health")
    finally:
        audio_service.reset_ffmpeg_cache()
    assert resp.status_code == 200
    body = resp.json()
    assert body["ffmpeg"] == {"available": False, "source": "none", "version": None, "path": None}
    assert body["status"] == "ok"
    assert body["auto_engine"] in ("local", "cloud", "demo")


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_health_rejects_other_methods(client, method):
    resp = getattr(client, method)("/api/health")
    assert resp.status_code == 405
    assert resp.json()["error"]["code"] == "METHOD_NOT_ALLOWED"
