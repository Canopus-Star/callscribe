"""统一错误体、404/405/500、CORS、日志与文件安全契约测试（API.md §0 / §2 / §4，DESIGN.md §9 / §10）。"""

from __future__ import annotations

import logging
import os
import re
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from cs_helpers import (
    assert_error,
    assert_no_secret_in_text,
    assert_validation_error,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)

UNIFIED_BODY_KEYS = {"error"}
UNIFIED_ERROR_KEYS = {"code", "message", "details"}


def _assert_unified(resp, status: int, allowed_codes: tuple[str, ...]):
    assert resp.status_code == status, f"期望 {status}，实际 {resp.status_code}: {resp.text[:200]}"
    body = resp.json()
    assert set(body.keys()) == UNIFIED_BODY_KEYS
    err = body["error"]
    assert set(err.keys()) == UNIFIED_ERROR_KEYS
    assert err["code"] in allowed_codes, f"错误码 {err['code']!r} 不在 {allowed_codes}"
    assert isinstance(err["message"], str) and err["message"].strip()
    assert err["details"] is None or isinstance(err["details"], (list, dict))
    assert resp.headers.get("cache-control") == "no-store"
    return err


# ---------------------------------------------------------------------------
# 未知路径 / 方法不允许
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/nope"),
        ("post", "/api/nope"),
        ("get", "/api/jobs/abc/unknown"),
        ("get", "/api/unknown/deep/path"),
        ("get", "/api"),
        ("delete", "/api/v2/settings"),
    ],
)
def test_unknown_api_paths_return_json_404_not_found(client, method, path):
    resp = getattr(client, method)(path)
    err = assert_error(resp, 404, "NOT_FOUND", "接口不存在")
    assert err["details"] is None
    assert resp.headers["content-type"].split(";")[0].strip() == "application/json"
    assert "<html" not in resp.text.lower()


def test_unknown_non_api_paths_are_not_json_errors(client):
    for path in ("/nope", "/history", "/workbench/abc", "/favicon.ico"):
        resp = client.get(path)
        assert resp.status_code == 404, f"{path} → {resp.status_code}"
        assert "application/json" not in resp.headers.get("content-type", "")
        assert '"error"' not in resp.text


@pytest.mark.parametrize(
    "method,path",
    [
        ("put", "/api/health"),
        ("post", "/api/health"),
        ("delete", "/api/health"),
        ("delete", "/api/jobs"),
        ("put", "/api/jobs"),
        ("post", "/api/stats"),
        ("post", "/api/settings"),
        ("delete", "/api/settings"),
        ("get", "/api/jobs/00000000000000000000000000000000/retry"),
        ("put", "/api/jobs/00000000000000000000000000000000/export"),
        ("post", "/api/jobs/00000000000000000000000000000000/speakers"),
        ("get", "/api/jobs/00000000000000000000000000000000/speakers"),
        ("post", "/api/jobs/00000000000000000000000000000000"),
    ],
)
def test_method_not_allowed_405_unified(client, method, path):
    resp = getattr(client, method)(path)
    err = assert_error(resp, 405, "METHOD_NOT_ALLOWED", "请求方法不被允许")
    assert err["details"] is None


# ---------------------------------------------------------------------------
# 请求体解析 / 校验错误统一体
# ---------------------------------------------------------------------------
def test_malformed_json_uses_unified_error_body(client):
    before = client.get("/api/settings").json()
    resp = client.put("/api/settings", content=b'{"default_engine": ', headers={"content-type": "application/json"})
    # 契约中 400 BAD_REQUEST（无法解析）与 422 VALIDATION_ERROR（请求体校验）均可能，但必须是统一错误体
    _assert_unified(resp, resp.status_code, ("BAD_REQUEST", "VALIDATION_ERROR"))
    assert resp.status_code in (400, 422)
    after = client.get("/api/settings").json()
    assert {k: v for k, v in before.items() if k != "updated_at"} == {k: v for k, v in after.items() if k != "updated_at"}

    _created, detail = upload_and_wait(client, synth_wav(3.0, 2, 16000), "malformed_patch.wav")
    job_id = detail["id"]
    resp = client.patch(f"/api/jobs/{job_id}/speakers", content=b"{oops", headers={"content-type": "application/json"})
    _assert_unified(resp, resp.status_code, ("BAD_REQUEST", "VALIDATION_ERROR"))
    assert resp.status_code in (400, 422)
    resp = client.patch(f"/api/jobs/{job_id}/speakers", json=["not", "an", "object"])
    assert_validation_error(resp)
    assert client.get(f"/api/jobs/{job_id}").json()["speakers"] == detail["speakers"]


def test_unexpected_exception_returns_unified_500(tmp_path, monkeypatch):
    from app.services import job_service

    def boom(*args, **kwargs):
        raise RuntimeError("secret-internal-detail C:/private/db/path.sqlite")

    data_dir = tmp_path / "data"
    with TestClient(create_app(data_dir), raise_server_exceptions=False) as client:
        monkeypatch.setattr(job_service, "list_jobs", boom)
        resp = client.get("/api/jobs")
        assert resp.status_code == 500
        body = resp.json()
        assert body == {"error": {"code": "INTERNAL_ERROR", "message": "服务器内部错误，请稍后重试", "details": None}}
        assert resp.headers.get("cache-control") == "no-store"
        assert resp.headers["content-type"].split(";")[0].strip() == "application/json"
        assert "secret-internal-detail" not in resp.text and "RuntimeError" not in resp.text
        assert "C:/private" not in resp.text and "Traceback" not in resp.text

        monkeypatch.undo()
        ok = client.get("/api/jobs")
        assert ok.status_code == 200 and ok.json()["total"] == 0


# ---------------------------------------------------------------------------
# 任务不存在 / 非法 ID 格式
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("job_id", ["0" * 32, "abc", "A" * 32, "0" * 31, "0" * 33, "g" * 32, "not-a-hex-id"])
def test_unknown_or_invalid_job_id_returns_404_across_endpoints(client, job_id):
    err = assert_error(client.get(f"/api/jobs/{job_id}"), 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    assert err["details"] is None
    assert_error(client.delete(f"/api/jobs/{job_id}"), 404, "JOB_NOT_FOUND")
    assert_error(client.post(f"/api/jobs/{job_id}/retry"), 404, "JOB_NOT_FOUND")
    assert_error(client.get(f"/api/jobs/{job_id}/export", params={"format": "txt"}), 404, "JOB_NOT_FOUND")
    assert_error(
        client.patch(f"/api/jobs/{job_id}/speakers", json={"speakers": [{"speaker_id": "spk0", "name": "甲"}]}),
        404,
        "JOB_NOT_FOUND",
    )


# ---------------------------------------------------------------------------
# CORS 未启用
# ---------------------------------------------------------------------------
def test_cors_not_enabled(client):
    resp = client.get("/api/health", headers={"Origin": "http://evil.example"})
    assert resp.status_code == 200
    lowered = {k.lower() for k in resp.headers.keys()}
    assert "access-control-allow-origin" not in lowered
    assert "access-control-allow-methods" not in lowered
    assert "access-control-allow-headers" not in lowered

    preflight = client.options(
        "/api/jobs",
        headers={
            "Origin": "http://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert preflight.status_code in (404, 405)
    assert "access-control-allow-origin" not in {k.lower() for k in preflight.headers.keys()}


# ---------------------------------------------------------------------------
# 恶意文件名 / 路径遍历防护
# ---------------------------------------------------------------------------
def test_malicious_filenames_stay_inside_uploads(client, tmp_path, data_dir):
    wav = synth_wav(2.0, 1, 16000)
    evil_names = [
        "../../evil0.wav",
        "..\\..\\evil1.wav",
        "sub/dir/evil2.wav",
        "C:\\Windows\\evil3.wav",
        "....//....//evil4.wav",
    ]
    job_ids = []
    for filename in evil_names:
        resp = upload_job(client, wav, filename, content_type="audio/wav")
        assert resp.status_code == 202, f"{filename!r} -> {resp.status_code}: {resp.text[:200]}"
        created = resp.json()
        job_ids.append(created["id"])

        # 原始文件名仅作为文本保存/展示
        assert "evil" in created["original_filename"]
        # 标题不得携带路径成分
        title = created["title"]
        assert isinstance(title, str) and title
        assert "/" not in title and "\\" not in title and ".." not in title

        # 服务端生成路径：uploads/{job_id}/audio.wav，且目录内只有该文件
        job_dir = data_dir / "uploads" / created["id"]
        assert job_dir.is_dir()
        assert sorted(p.name for p in job_dir.iterdir()) == ["audio.wav"]
        assert (job_dir / "audio.wav").read_bytes() == wav

        detail = wait_terminal(client, created["id"])
        assert detail["status"] == "completed"
        assert "evil" in detail["original_filename"]

        # 导出附件名同样不含路径成分
        exp = client.get(f"/api/jobs/{created['id']}/export", params={"format": "txt"})
        assert exp.status_code == 200
        disposition = exp.headers["content-disposition"]
        assert re.search(r'filename="callscribe-[0-9a-f]{8}\.txt"', disposition)
        utf8_part = disposition.split("filename*=UTF-8''", 1)[1]
        decoded = unquote(utf8_part)
        assert "/" not in decoded and "\\" not in decoded and ".." not in decoded

    # 仓库/临时目录之外没有任何 evil* 文件被写出；upload 目录之外无新增文件
    leaked = []
    for root, _dirs, files in os.walk(tmp_path):
        for name in files:
            if name.startswith("evil"):
                leaked.append(os.path.join(root, name))
    assert leaked == [], f"恶意文件名不应产生任何 evil* 文件：{leaked}"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data"]
    allowed_top = {"callscribe.db", "callscribe.db-wal", "callscribe.db-shm", "callscribe.db-journal", "uploads", "work", "models"}
    extra_top = {p.name for p in data_dir.iterdir()} - allowed_top
    assert extra_top == set(), f"数据目录顶层出现意外条目：{extra_top}"
    uploads_children = sorted(p.name for p in (data_dir / "uploads").iterdir())
    assert uploads_children == sorted(job_ids)
    # work/{id} 在任务结束后应清理
    for job_id in job_ids:
        assert not (data_dir / "work" / job_id).exists()


# ---------------------------------------------------------------------------
# 日志不记录密钥 / 请求体
# ---------------------------------------------------------------------------
def test_api_keys_never_logged(client, caplog):
    caplog.set_level(logging.DEBUG)
    cloud_key = "sk-test-logguard-111122223333"
    llm_key = "sk-test-logguard-444455556666"
    r = client.put(
        "/api/settings",
        json={
            "cloud_asr": {"base_url": "https://asr.example.test/v1", "model": "m1", "api_key": cloud_key},
            "llm": {"enabled": True, "base_url": "https://llm.example.test/v1", "model": "m2", "api_key": llm_key},
        },
    )
    assert r.status_code == 200
    # 触发含 Key 的校验错误
    r = client.put("/api/settings", json={"cloud_asr": {"api_key": "has\nnewline-" + cloud_key}})
    assert r.status_code == 422
    r = client.put("/api/settings", json={"cloud_asr": {"api_key": cloud_key, "bogus": 1}})
    assert r.status_code == 422
    assert_no_secret_in_text(caplog.text, [cloud_key, llm_key], "日志")
    assert "sk-test-logguard" not in caplog.text
    # 对客户端而言密钥只以掩码出现
    s = client.get("/api/settings")
    assert s.json()["cloud_asr"]["api_key_masked"] == "sk-****3333"
    assert s.json()["llm"]["api_key_masked"] == "sk-****6666"
    assert cloud_key not in s.text and llm_key not in s.text
