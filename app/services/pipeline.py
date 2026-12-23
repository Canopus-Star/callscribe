"""转写管线：probing → extracting → transcribing → merging → summarizing → done（DESIGN §6）。"""

from __future__ import annotations

import logging
import math
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import config, db
from ..engines import registry
from ..engines.base import RawSegment, TranscribeRequest
from ..errors import AppError
from . import audio, job_service, settings_service, summarizer

logger = logging.getLogger("callscribe.pipeline")

TASK_ERROR_CODES = {
    "ENGINE_UNAVAILABLE",
    "FFMPEG_MISSING",
    "UNSUPPORTED_AUDIO",
    "CLOUD_ASR_ERROR",
    "LOCAL_ASR_ERROR",
    "TRANSCRIBE_FAILED",
    "INTERNAL_ERROR",
    "INTERRUPTED",
}


class _JobGone(Exception):
    """任务在处理过程中被删除（或状态已不属于本流程）——静默中止。"""


def _short_reason(exc: Exception) -> str:
    text = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if len(text) > 120:
        text = text[:120]
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class _ProgressMapper:
    """把引擎回调的 0–100 进度映射到 jobs.progress 的 20–80 区间（DESIGN §6.1 / §7.1）。

    - demo：单次生成流，线性映射 20–80。
    - 单声道：单轨线性映射 20–80。
    - 双声道（local/cloud）：第 1 声道 20–50，第 2 声道 50–80（引擎在每轨开始时回调 0）。
    """

    def __init__(self, job_id: str, data_dir: Path, *, dual: bool, engine_name: str) -> None:
        self.job_id = job_id
        self.data_dir = data_dir
        self.tracks = 2 if dual else 1
        self.single_stream = engine_name == "demo" or self.tracks == 1
        self.track_index = 0
        self.last = 0
        self.current = 20

    def __call__(self, percent: int) -> None:
        try:
            p = int(percent)
        except (TypeError, ValueError):
            return
        p = max(0, min(100, p))
        if self.single_stream:
            mapped = 20 + int(p * 60 / 100)
        else:
            if p == 0 and self.last > 0:
                self.track_index = min(self.track_index + 1, self.tracks - 1)
            self.last = p
            if self.track_index == 0:
                mapped = 20 + int(p * 30 / 100)
            else:
                mapped = 50 + int(p * 30 / 100)
        mapped = max(self.current, min(80, mapped))
        if mapped > self.current:
            self.current = mapped
            try:
                job_service.update_progress(self.data_dir, self.job_id, mapped)
            except Exception:  # pragma: no cover - 进度写回失败不影响主流程
                logger.debug("progress update failed for job %s", self.job_id, exc_info=True)


def merge_segments(raw_segments: list[RawSegment], duration_ms: int, audio_mode: str) -> list[dict[str, Any]]:
    """时间轴合并规则（DESIGN §6.5，确定性）。

    返回 [{idx, start_ms, end_ms, speaker_id, text}]。
    每个输出分段满足 `0 <= start < end <= duration_sec`（2 位小数）：
    起点已到达/越过音频末尾的片段直接丢弃；取整后的最小时长补齐不越过时长。
    """
    duration_sec = max(0.0, duration_ms / 1000.0)
    items: list[dict[str, Any]] = []
    for seg in raw_segments or []:
        text = (getattr(seg, "text", "") or "").strip()
        if not text:
            continue
        try:
            start = float(seg.start)
            if not math.isfinite(start):
                start = duration_sec if start > 0 else 0.0
        except (TypeError, ValueError):
            start = 0.0
        try:
            end = float(seg.end)
            if not math.isfinite(end):
                end = start if (end != end or end < 0) else duration_sec
        except (TypeError, ValueError):
            end = start
        start = max(0.0, start)
        if start >= duration_sec:
            # 起点已在音频时长之外：无法构成合法区间，直接丢弃
            continue
        end = min(max(end, start), duration_sec)
        if end - start < 0.05:
            end = min(duration_sec, start + 0.05)
        try:
            channel = int(seg.channel)
        except (TypeError, ValueError):
            channel = 0
        items.append(
            {
                "start": start,
                "end": end,
                "text": text,
                "channel": channel,
                "speaker_id": str(seg.speaker_id),
            }
        )

    items.sort(key=lambda it: (it["start"], it["channel"], it["end"]))

    merged: list[dict[str, Any]] = []
    for it in items:
        if merged:
            cur = merged[-1]
            if (
                cur["speaker_id"] == it["speaker_id"]
                and len(cur["text"]) + len(it["text"]) <= 400
                and it["start"] - cur["end"] <= 0.5
                and it["end"] - cur["start"] <= 20.0
            ):
                cur["text"] = cur["text"] + it["text"]
                cur["end"] = max(cur["end"], it["end"])
                continue
        merged.append(dict(it))

    # 输出阶段以 0.01 s（百分之一秒）为整数刻度收敛：start_cs < end_cs <= max_cs
    max_cs = int(math.floor(duration_sec * 100 + 1e-9))
    result: list[dict[str, Any]] = []
    for it in merged:
        start_cs = max(0, int(round(it["start"] * 100)))
        if start_cs >= max_cs:
            # 2 位小数精度下已放不进音频时长内的非空区间 → 丢弃
            continue
        end_cs = min(int(round(it["end"] * 100)), max_cs)
        if end_cs <= start_cs:
            # 最小长度补到 0.01 s，但不得越过时长（由 start_cs < max_cs 保证可补位）
            end_cs = min(start_cs + 1, max_cs)
        result.append(
            {
                "idx": len(result),
                "start_ms": start_cs * 10,
                "end_ms": end_cs * 10,
                "speaker_id": it["speaker_id"],
                "text": it["text"],
            }
        )
    return result


def run_job(job_id: str, data_dir: str | Path) -> None:
    """队列工作线程的任务入口：绝不向外抛出异常，任何失败都写回 jobs。"""
    data_dir = Path(data_dir)
    try:
        _run_job(job_id, data_dir)
    except _JobGone:
        logger.info("job %s no longer active; abort", job_id)
    except AppError as exc:
        code = exc.code if exc.code in TASK_ERROR_CODES else "INTERNAL_ERROR"
        message = exc.message if exc.code in TASK_ERROR_CODES else "处理过程中发生内部错误，请重试"
        logger.info("job %s failed: %s", job_id, code)
        job_service.fail_job(data_dir, job_id, code, message)
    except Exception:
        logger.exception("job %s failed with unexpected error", job_id)
        job_service.fail_job(data_dir, job_id, "INTERNAL_ERROR", "处理过程中发生内部错误，请重试")
    finally:
        audio.remove_work_dir(data_dir, job_id)


def _run_job(job_id: str, data_dir: Path) -> None:
    with closing(db.connect(data_dir)) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None or row["status"] != "queued":
        raise _JobGone()
    job = dict(row)
    delay_ms = config.demo_delay_ms()

    settings = settings_service.load_app_settings(data_dir)
    peek_engine, peek_status = registry.resolve_engine(job["engine_requested"], settings)

    def _delay() -> None:
        if delay_ms > 0 and peek_engine == "demo":
            time.sleep(delay_ms / 1000.0)

    started = {"done": job.get("started_at") is not None}

    def set_stage(stage: str, message: str, progress: int, extra: dict[str, Any] | None = None) -> None:
        fields: dict[str, Any] = {
            "status": "processing",
            "stage": stage,
            "stage_message": message,
            "progress": int(progress),
        }
        if not started["done"]:
            fields["started_at"] = config.utc_now_iso()
            started["done"] = True
        if extra:
            fields.update(extra)
        if job_service.update_job_fields(data_dir, job_id, fields) == 0:
            raise _JobGone()

    # ---------------- probing ----------------
    _delay()
    set_stage("probing", "正在解析音频信息", 1)
    audio_path = data_dir / job["stored_path"]
    info = audio.probe(audio_path, job["file_ext"])
    if job_service.update_job_fields(
        data_dir,
        job_id,
        {
            "duration_ms": info.duration_ms,
            "channels": info.channels,
            "sample_rate": info.sample_rate,
            "audio_mode": info.audio_mode,
        },
    ) == 0:
        raise _JobGone()

    # ---------------- extracting ----------------
    _delay()
    set_stage("extracting", "正在转码音频", 8)
    work_dir = data_dir / "work" / job_id
    tracks: list[tuple[str, str, Path]] = []
    if peek_engine != "demo" and peek_status.available:
        tracks = audio.extract_tracks(audio_path, info, work_dir)

    # ---------------- transcribing ----------------
    _delay()
    settings = settings_service.load_app_settings(data_dir)
    engine_name, engine_status = registry.resolve_engine(job["engine_requested"], settings)
    is_demo = engine_name == "demo"
    set_stage(
        "transcribing",
        "正在转写（准备引擎）",
        20,
        extra={"engine_used": engine_name, "is_demo": 1 if is_demo else 0},
    )
    if not engine_status.available:
        message = engine_status.message + ("。" + engine_status.hint if engine_status.hint else "")
        raise AppError("ENGINE_UNAVAILABLE", message)

    if not is_demo and not tracks:
        tracks = audio.extract_tracks(audio_path, info, work_dir)

    if engine_name == "local":
        model_name = settings.local_model
    elif engine_name == "cloud":
        model_name = settings.cloud_asr_model
    else:
        model_name = ""
    requested_language = job.get("language") or settings.language or "auto"

    request = TranscribeRequest(
        job_id=job_id,
        audio_path=audio_path,
        work_dir=work_dir,
        audio_info=info,
        tracks=tracks,
        language=requested_language,
        model=model_name,
        settings=settings,
    )
    engine = registry.get_engine(engine_name)
    mapper = _ProgressMapper(job_id, data_dir, dual=(info.audio_mode == "dual"), engine_name=engine_name)
    try:
        result = engine.transcribe(request, mapper)
    except AppError:
        raise
    except Exception as exc:
        raise AppError("TRANSCRIBE_FAILED", f"转写失败：{_short_reason(exc)}")
    if result is None or not hasattr(result, "segments"):
        raise AppError("TRANSCRIBE_FAILED", "转写失败：引擎未返回结果")

    # ---------------- merging ----------------
    _delay()
    set_stage("merging", "正在合并时间轴", 80)
    speakers = job_service.default_speakers_for_mode(info.audio_mode)
    merged = merge_segments(list(result.segments or []), info.duration_ms, info.audio_mode)
    transcript_text = "\n".join(item["text"] for item in merged)

    # ---------------- summarizing ----------------
    _delay()
    if not job_service.save_transcription(
        data_dir,
        job_id,
        speakers,
        merged,
        transcript_text,
        stage="summarizing",
        stage_message="正在生成摘要",
        progress=88,
    ):
        raise _JobGone()

    settings = settings_service.load_app_settings(data_dir)  # 摘要阶段始终读取最新 LLM 设置
    effective_language = getattr(result, "language", None) or requested_language
    speaker_names = {sp["speaker_id"]: sp["name"] for sp in speakers}
    speaker_roles = {sp["speaker_id"]: sp["role"] for sp in speakers}
    segment_dicts = [
        {
            "speaker_id": item["speaker_id"],
            "speaker_name": speaker_names.get(item["speaker_id"], item["speaker_id"]),
            "role": speaker_roles.get(item["speaker_id"], ""),
            "text": item["text"],
            "start_ms": item["start_ms"],
            "end_ms": item["end_ms"],
        }
        for item in merged
    ]
    try:
        summary = summarizer.summarize(
            segment_dicts,
            speakers,
            info.duration_ms,
            info.audio_mode,
            effective_language,
            settings,
        )
    except Exception:
        logger.exception("job %s summarizer failed; fallback to rule summary", job_id)
        summary = summarizer.build_rule_summary(
            segment_dicts,
            speakers,
            info.duration_ms,
            info.audio_mode,
            effective_language,
            fallback_reason="AI 摘要不可用，已回退规则摘要",
        )

    if not job_service.complete_job(data_dir, job_id, summary, effective_language):
        raise _JobGone()
    logger.info("job %s completed engine=%s segments=%d", job_id, engine_name, len(merged))
