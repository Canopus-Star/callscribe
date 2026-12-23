"""上传校验、损坏音频、失败重试、删除、processing 守卫（API.md §3.4 / §3.7 / §3.8 / §2.2 / §2.3）。"""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.main import create_app
from cs_helpers import (
    CORRUPT_WAV,
    JOB_DETAIL_KEYS,
    STAGE_ORDER,
    ZERO_FRAME_WAV,
    assert_cache_no_store,
    assert_completed_demo,
    assert_error,
    assert_iso_z,
    assert_job_detail_shape,
    assert_list_item_shape,
    assert_validation_error,
    synth_wav,
    upload_and_wait,
    upload_job,
    wait_terminal,
)


def _upload_dirs(data_dir):
    uploads = data_dir / "uploads"
    return [p.name for p in uploads.iterdir()] if uploads.is_dir() else []


def _job_count(client) -> int:
    resp = client.get("/api/jobs")
    assert resp.status_code == 200
    return resp.json()["total"]


# ---------------------------------------------------------------------------
# 上传校验
# ---------------------------------------------------------------------------
def test_upload_rejects_unsupported_extensions(client, data_dir):
    for filename, fragment in (("notes.txt", ".txt"), ("noextension", ""), ("archive.exe", ".exe")):
        resp = upload_job(client, b"hello world", filename)
        err = assert_error(resp, 415, "UNSUPPORTED_FILE_TYPE")
        assert err["message"].startswith(f"不支持的文件类型：{fragment}")
        assert "wav" in err["message"] and "mp3" in err["message"]
        assert err["details"] is None
    assert _upload_dirs(data_dir) == []
    assert _job_count(client) == 0
    assert client.get("/api/stats").json()["total_jobs"] == 0


def test_upload_empty_file_returns_400(client, data_dir):
    resp = upload_job(client, b"", "empty.wav")
    err = assert_error(resp, 400, "EMPTY_FILE", "文件为空，无法上传")
    assert err["details"] is None
    assert _upload_dirs(data_dir) == []
    assert _job_count(client) == 0


def test_upload_missing_file_field_returns_422(client):
    resp = client.post("/api/jobs", data={"title": "没有文件"})
    err = assert_validation_error(resp, field="file")
    assert err["details"][0]["field"] == "file"


def test_upload_invalid_engine_and_language_422(client, data_dir):
    wav = synth_wav(1.0, 1, 16000)
    resp = upload_job(client, wav, "bad_engine.wav", engine="gpt")
    assert_validation_error(resp, field="engine")
    resp = upload_job(client, wav, "bad_language.wav", language="fr")
    assert_validation_error(resp, field="language")
    assert _job_count(client) == 0
    assert _upload_dirs(data_dir) == []


def test_upload_too_large_413_and_exact_limit_boundary(client, data_dir):
    """超过 max_upload_mb → 413 并清理半成品；恰好等于上限允许通过（API §3.4 / DESIGN §12）。"""
    assert client.put("/api/settings", json={"max_upload_mb": 1}).status_code == 200
    assert client.get("/api/health").json()["queue"]["max_upload_mb"] == 1

    limit = 1024 * 1024
    over = b"\x00" * (limit + 1)
    resp = upload_job(client, over, "too_big.wav")
    err = assert_error(resp, 413, "FILE_TOO_LARGE")
    assert "文件超过 1 MB 上限" in err["message"] and "请压缩或裁剪后重试" in err["message"]
    assert err["details"] is None
    assert _job_count(client) == 0
    assert _upload_dirs(data_dir) == [], "413 后应清理未完成的落盘目录"

    # 恰好等于上限：接受（202），随后因内容不是有效音频而任务失败（不是 413）
    exact = b"\x00" * limit
    resp = upload_job(client, exact, "exact_limit.wav")
    assert resp.status_code == 202, f"恰好等于上限应通过上传校验：{resp.status_code} {resp.text[:200]}"
    detail = wait_terminal(client, resp.json()["id"])
    assert detail["status"] == "failed"
    ffmpeg_available = client.get("/api/health").json()["ffmpeg"]["available"]
    expected_code = "UNSUPPORTED_AUDIO" if ffmpeg_available else "FFMPEG_MISSING"
    assert detail["error_code"] == expected_code

    # 恢复默认上限即时生效
    assert client.put("/api/settings", json={"max_upload_mb": 200}).status_code == 200
    assert client.get("/api/health").json()["queue"]["max_upload_mb"] == 200


# ---------------------------------------------------------------------------
# 损坏音频 → failed
# ---------------------------------------------------------------------------
def test_corrupt_audio_task_fails_with_reasonable_error_code(client, data_dir):
    ffmpeg_available = client.get("/api/health").json()["ffmpeg"]["available"]
    allowed = {"UNSUPPORTED_AUDIO"} if ffmpeg_available else {"UNSUPPORTED_AUDIO", "FFMPEG_MISSING"}

    resp = upload_job(client, CORRUPT_WAV, "damaged.wav")
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    detail = wait_terminal(client, job_id)

    assert_job_detail_shape(detail)
    assert detail["status"] == "failed"
    assert detail["stage"] == "failed"
    assert detail["progress"] < 100
    assert detail["error_code"] in allowed, f"损坏音频 error_code 应为 {allowed}，实际 {detail['error_code']!r}"
    assert isinstance(detail["error_message"], str) and detail["error_message"].strip()
    assert len(detail["error_message"]) <= 300 and "\n" not in detail["error_message"]
    assert str(data_dir) not in detail["error_message"] and "Traceback" not in detail["error_message"]
    assert detail["is_demo"] is False and detail["engine_used"] is None
    assert detail["language"] is None
    assert detail["segment_count"] == 0 and detail["char_count"] == 0
    assert detail["segments"] == [] and detail["speakers"] == [] and detail["summary"] is None
    assert_iso_z(detail["started_at"], "started_at")
    assert_iso_z(detail["completed_at"], "completed_at")
    assert set(detail.keys()) == JOB_DETAIL_KEYS

    # 失败任务：不可导出、不可改名、可重试
    assert_error(client.get(f"/api/jobs/{job_id}/export?format=txt"), 409, "EXPORT_NOT_READY", "任务尚未完成，暂不能导出")

    # 0 帧 WAV（合法头但时长为 0）→ UNSUPPORTED_AUDIO（不依赖 ffmpeg）
    resp = upload_job(client, ZERO_FRAME_WAV, "zero_frames.wav")
    assert resp.status_code == 202
    zero_detail = wait_terminal(client, resp.json()["id"])
    assert zero_detail["status"] == "failed"
    assert zero_detail["error_code"] == "UNSUPPORTED_AUDIO"
    assert zero_detail["error_message"]

    # 伪造的 .mp3（非 WAV，走 ffmpeg 路径）→ failed + 音频类错误码
    resp = upload_job(client, CORRUPT_WAV, "fake.mp3", content_type="audio/mpeg")
    assert resp.status_code == 202
    mp3_detail = wait_terminal(client, resp.json()["id"])
    assert mp3_detail["status"] == "failed"
    assert mp3_detail["error_code"] in ("UNSUPPORTED_AUDIO", "FFMPEG_MISSING")


# ---------------------------------------------------------------------------
# 重试
# ---------------------------------------------------------------------------
def test_retry_only_failed_job_and_resets_state(client):
    corrupt_resp = upload_job(client, CORRUPT_WAV, "retry_me.wav", title="待重试任务")
    assert corrupt_resp.status_code == 202
    job_id = corrupt_resp.json()["id"]
    failed = wait_terminal(client, job_id)
    assert failed["status"] == "failed"

    resp = client.post(f"/api/jobs/{job_id}/retry")
    assert resp.status_code == 202, resp.text
    assert_cache_no_store(resp)
    reset = resp.json()
    assert_job_detail_shape(reset)
    assert reset["id"] == job_id
    assert set(reset.keys()) == JOB_DETAIL_KEYS
    assert reset["title"] == "待重试任务"
    assert reset["original_filename"] == "retry_me.wav"
    assert reset["file_size"] == len(CORRUPT_WAV)
    assert reset["engine_requested"] == "auto"
    assert reset["error_code"] is None and reset["error_message"] is None
    assert reset["engine_used"] is None and reset["is_demo"] is False
    assert reset["language"] is None and reset["summary"] is None
    assert reset["segments"] == [] and reset["speakers"] == []
    assert reset["segment_count"] == 0 and reset["char_count"] == 0
    assert reset["completed_at"] is None
    # API §3.8：202 响应为重置后的 JobDetail（queued / 已重新排队 / progress 0）
    assert reset["status"] == "queued"
    assert reset["stage"] == "queued"
    assert reset["stage_message"] == "已重新排队"
    assert reset["progress"] == 0
    assert reset["started_at"] is None

    # 重新入队并再次失败（文件仍然损坏）
    again = wait_terminal(client, job_id)
    assert again["status"] == "failed"
    assert again["error_code"] == failed["error_code"]

    # 已完成任务不可重试
    _created, done = upload_and_wait(client, synth_wav(1.5, 1, 16000), "done.wav")
    assert done["status"] == "completed"
    resp = client.post(f"/api/jobs/{done['id']}/retry")
    assert_error(resp, 409, "JOB_NOT_RETRYABLE", "仅失败的任务可以重试")
    # 完成后状态未被破坏
    after = client.get(f"/api/jobs/{done['id']}").json()
    assert after["status"] == "completed" and after["segments"] == done["segments"]

    # 不存在的任务 / 非法 id
    missing = "0" * 32
    assert_error(client.post(f"/api/jobs/{missing}/retry"), 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    assert_error(client.post("/api/jobs/not-a-valid-id/retry"), 404, "JOB_NOT_FOUND")


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------
def test_delete_completed_job_removes_files_and_returns_404(client, data_dir):
    _created, detail = upload_and_wait(client, synth_wav(4.0, 2, 16000), "to_delete.wav")
    job_id = detail["id"]
    upload_dir = data_dir / "uploads" / job_id
    work_dir = data_dir / "work" / job_id
    assert (upload_dir / "audio.wav").is_file()

    resp = client.delete(f"/api/jobs/{job_id}")
    assert resp.status_code == 200
    assert_cache_no_store(resp)
    body = resp.json()
    assert set(body.keys()) == {"deleted", "job_id"}
    assert body == {"deleted": True, "job_id": job_id}

    assert not upload_dir.exists(), "删除后应清理 uploads/{id}/"
    assert not work_dir.exists(), "删除后应清理 work/{id}/"
    assert_error(client.get(f"/api/jobs/{job_id}"), 404, "JOB_NOT_FOUND", "任务不存在或已被删除")
    assert_error(client.delete(f"/api/jobs/{job_id}"), 404, "JOB_NOT_FOUND")
    assert_error(client.get(f"/api/jobs/{job_id}/export?format=json"), 404, "JOB_NOT_FOUND")
    listing = client.get("/api/jobs").json()
    assert listing["total"] == 0 and listing["items"] == []
    stats = client.get("/api/stats").json()
    assert stats["total_jobs"] == 0 and stats["total_segments"] == 0


def test_delete_failed_job(client, data_dir):
    resp = upload_job(client, CORRUPT_WAV, "failed_delete.wav")
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    failed = wait_terminal(client, job_id)
    assert failed["status"] == "failed"
    # 失败任务同样持有所上传文件
    assert (data_dir / "uploads" / job_id / "audio.wav").is_file()
    resp = client.delete(f"/api/jobs/{job_id}")
    assert resp.status_code == 200 and resp.json() == {"deleted": True, "job_id": job_id}
    assert not (data_dir / "uploads" / job_id).exists()
    assert_error(client.get(f"/api/jobs/{job_id}"), 404, "JOB_NOT_FOUND")


# ---------------------------------------------------------------------------
# processing 状态下的守卫与阶段/进度不变量
# ---------------------------------------------------------------------------
STAGE_PROGRESS_RANGE = {
    "queued": (0, 0),
    "probing": (1, 8),
    "extracting": (8, 20),
    "transcribing": (20, 80),
    "merging": (80, 88),
    "summarizing": (88, 98),
    "done": (100, 100),
    "failed": (0, 99),
}


def test_processing_state_guards_and_stage_progress(tmp_path, monkeypatch):
    """借助契约调试开关 CALLSCRIBE_DEMO_DELAY_MS（DESIGN §5.4）观察 processing 态与阶段/进度区间（DESIGN §6.1）。"""
    monkeypatch.setenv("CALLSCRIBE_DEMO_DELAY_MS", "350")
    data_dir = tmp_path / "data"
    app = create_app(data_dir)
    with TestClient(app) as client:
        wav = synth_wav(4.0, 1, 16000)
        resp = upload_job(client, wav, "processing_state.wav")
        assert resp.status_code == 202
        job_id = resp.json()["id"]

        samples: list[tuple[str, str, int, str | None]] = []
        processing_detail = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            r = client.get(f"/api/jobs/{job_id}")
            assert r.status_code == 200
            d = r.json()
            samples.append((d["status"], d["stage"], d["progress"], d["engine_used"]))
            if d["status"] == "processing":
                processing_detail = d
                break
            time.sleep(0.01)
        assert processing_detail is not None, f"未观察到 processing 态：{samples}"

        # 处理中：结构合法但尚未产出任何结果
        assert_job_detail_shape(processing_detail)
        assert processing_detail["segments"] == []
        assert processing_detail["speakers"] == []
        assert processing_detail["summary"] is None
        assert processing_detail["segment_count"] == 0 and processing_detail["char_count"] == 0
        assert processing_detail["completed_at"] is None

        # 处理中禁止：导出 / 重试 / 改名 / 删除（API §3.7–§3.10）
        assert_error(
            client.get(f"/api/jobs/{job_id}/export?format=txt"), 409, "EXPORT_NOT_READY", "任务尚未完成，暂不能导出"
        )
        assert_error(client.post(f"/api/jobs/{job_id}/retry"), 409, "JOB_NOT_RETRYABLE", "仅失败的任务可以重试")
        assert_error(
            client.patch(f"/api/jobs/{job_id}/speakers", json={"speakers": [{"speaker_id": "spk0", "name": "新名字"}]}),
            409,
            "JOB_NOT_EDITABLE",
            "任务完成后才能修改说话人名称",
        )
        assert_error(client.delete(f"/api/jobs/{job_id}"), 409, "JOB_BUSY", "任务正在处理中，暂不能删除，请稍后再试")

        # 仍在处理中（删除被拒后任务继续）：health.queue.processing == 1
        health = client.get("/api/health").json()
        assert health["queue"]["processing"] == 1

        # 列表项：非 completed 时产物计数为 0、summary_source 为 null
        items = client.get("/api/jobs").json()["items"]
        item = next(it for it in items if it["id"] == job_id)
        assert_list_item_shape(item)
        assert item["status"] in ("queued", "processing")
        assert item["speaker_count"] == 0 and item["segment_count"] == 0
        assert item["summary_source"] is None

        # 继续轮询直到终态，收集完整轨迹
        terminal = None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            d = client.get(f"/api/jobs/{job_id}").json()
            samples.append((d["status"], d["stage"], d["progress"], d["engine_used"]))
            if d["status"] in ("completed", "failed"):
                terminal = d
                break
            time.sleep(0.02)
        assert terminal is not None, "处理中的任务应最终进入终态"
        assert terminal["status"] == "completed"
        assert_completed_demo(terminal, duration_ms=4000, audio_mode="mono")

        # 阶段顺序固定且只前进；进度只增不减；各阶段 progress 落在 DESIGN §6.1 区间
        observed_stages = []
        prev_progress = -1
        seen_terminal = False
        for status, stage, progress, _engine_used in samples:
            if seen_terminal:
                break
            low_high = STAGE_PROGRESS_RANGE[stage]
            assert low_high[0] <= progress <= low_high[1], f"stage={stage} 的 progress={progress} 超出区间 {low_high}"
            assert progress >= prev_progress, f"progress 只增不减：{prev_progress} -> {progress}（samples={samples}）"
            prev_progress = progress
            if stage in STAGE_ORDER:
                assert not observed_stages or STAGE_ORDER.index(stage) >= STAGE_ORDER.index(observed_stages[-1]), (
                    f"阶段顺序回退：{observed_stages} -> {stage}"
                )
                if not observed_stages or observed_stages[-1] != stage:
                    observed_stages.append(stage)
            if status in ("completed", "failed"):
                seen_terminal = True
        assert len(observed_stages) >= 3, f"应观察到多个连续阶段：{observed_stages}"
        assert observed_stages[0] == "probing", f"首个阶段应为 probing：{observed_stages}"
        # 结束后队列计数归零
        health = client.get("/api/health").json()
        assert health["queue"]["processing"] == 0 and health["queue"]["pending"] == 0
