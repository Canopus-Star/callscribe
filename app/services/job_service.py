"""任务 CRUD、列表/搜索/分页、统计、说话人改名与启动恢复（DESIGN §8 / API §3.4–§3.11）。"""

from __future__ import annotations

import json
import logging
import math
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import config, db
from ..errors import AppError
from . import audio

logger = logging.getLogger("callscribe.jobs")

_UNSET = object()


def default_speakers_for_mode(audio_mode: str) -> list[dict[str, Any]]:
    """按 audio_mode 返回默认说话人定义（DESIGN §6.4）。"""
    if audio_mode == "dual":
        return [
            {"speaker_id": "spk0", "name": "坐席", "default_name": "坐席", "role": "agent", "channel": 0},
            {"speaker_id": "spk1", "name": "客户", "default_name": "客户", "role": "customer", "channel": 1},
        ]
    return [{"speaker_id": "spk0", "name": "说话人 1", "default_name": "说话人 1", "role": "speaker", "channel": 0}]


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


# ---------------------------------------------------------------------------
# 创建 / 读取
# ---------------------------------------------------------------------------
def create_job(
    data_dir: str | Path,
    *,
    job_id: str,
    title: str,
    original_filename: str,
    file_ext: str,
    file_size: int,
    stored_path: str,
    engine_requested: str,
    language_requested: str,
) -> None:
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, title, original_filename, file_ext, file_size, stored_path,
                    status, stage, stage_message, progress, engine_requested, is_demo,
                    language, transcript_text, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', 'queued', '排队等待中', 0, ?, 0, ?, '', ?, ?)
                """,
                (
                    job_id,
                    title,
                    original_filename,
                    file_ext,
                    file_size,
                    stored_path,
                    engine_requested,
                    language_requested,
                    now,
                    now,
                ),
            )


def job_exists(data_dir: str | Path, job_id: str) -> bool:
    with closing(db.connect(data_dir)) as conn:
        return conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is not None


def _speakers_with_counts(conn: Any, job_id: str) -> list[dict[str, Any]]:
    counts = Counter()
    for row in conn.execute("SELECT speaker_id FROM segments WHERE job_id = ?", (job_id,)).fetchall():
        counts[row["speaker_id"]] += 1
    sp_rows = conn.execute(
        "SELECT speaker_id, name, default_name, role, channel FROM speakers WHERE job_id = ? "
        "ORDER BY channel ASC, speaker_id ASC",
        (job_id,),
    ).fetchall()
    speakers: list[dict[str, Any]] = []
    for sp in sp_rows:
        speakers.append(
            {
                "speaker_id": sp["speaker_id"],
                "name": sp["name"],
                "default_name": sp["default_name"],
                "role": sp["role"],
                "channel": sp["channel"],
                "renamed": sp["name"] != sp["default_name"],
                "segment_count": counts.get(sp["speaker_id"], 0),
            }
        )
    return speakers


def _segments_with_names(conn: Any, job_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT sg.idx, sg.start_ms, sg.end_ms, sg.speaker_id, sg.text,
               sp.name AS speaker_name, sp.role AS role, sp.channel AS channel
        FROM segments sg
        LEFT JOIN speakers sp ON sp.job_id = sg.job_id AND sp.speaker_id = sg.speaker_id
        WHERE sg.job_id = ?
        ORDER BY sg.idx ASC
        """,
        (job_id,),
    ).fetchall()
    segments: list[dict[str, Any]] = []
    for r in rows:
        speaker_name = r["speaker_name"] if r["speaker_name"] is not None else r["speaker_id"]
        segments.append(
            {
                "index": r["idx"],
                "start": round(r["start_ms"] / 1000.0, 2),
                "end": round(r["end_ms"] / 1000.0, 2),
                "speaker_id": r["speaker_id"],
                "speaker_name": speaker_name,
                "role": r["role"] or "",
                "channel": r["channel"] if r["channel"] is not None else 0,
                "text": r["text"],
            }
        )
    return segments


def _parse_summary(summary_json: str | None) -> dict[str, Any] | None:
    if not summary_json:
        return None
    try:
        value = json.loads(summary_json)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _detail_from_row(conn: Any, row: Any) -> dict[str, Any]:
    job_id = row["id"]
    completed = row["status"] == "completed"
    duration_ms = row["duration_ms"]
    speakers: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    if completed:
        speakers = _speakers_with_counts(conn, job_id)
        segments = _segments_with_names(conn, job_id)
    summary = _parse_summary(row["summary_json"]) if completed else None
    language = row["language"] if completed else None
    return {
        "id": job_id,
        "title": row["title"],
        "original_filename": row["original_filename"],
        "file_ext": row["file_ext"],
        "file_size": row["file_size"],
        "duration_ms": duration_ms,
        "duration_sec": round(duration_ms / 1000.0, 1) if duration_ms is not None else None,
        "channels": row["channels"],
        "sample_rate": row["sample_rate"],
        "audio_mode": row["audio_mode"],
        "status": row["status"],
        "stage": row["stage"],
        "stage_message": row["stage_message"],
        "progress": row["progress"],
        "engine_requested": row["engine_requested"],
        "engine_used": row["engine_used"],
        "is_demo": bool(row["is_demo"]),
        "language": language,
        "error_code": row["error_code"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "started_at": row["started_at"],
        "completed_at": row["completed_at"],
        "segment_count": len(segments),
        "char_count": sum(len(seg["text"]) for seg in segments),
        "speakers": speakers,
        "summary": summary,
        "segments": segments,
    }


def get_job_detail(data_dir: str | Path, job_id: str) -> dict[str, Any] | None:
    with closing(db.connect(data_dir)) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            return None
        return _detail_from_row(conn, row)


def require_job_detail(data_dir: str | Path, job_id: str) -> dict[str, Any]:
    detail = get_job_detail(data_dir, job_id)
    if detail is None:
        raise AppError("JOB_NOT_FOUND", "任务不存在或已被删除", status_code=404)
    return detail


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------
_LIST_SQL = """
SELECT j.id, j.title, j.original_filename, j.file_ext, j.file_size, j.duration_ms, j.channels,
       j.audio_mode, j.status, j.stage, j.progress, j.engine_used, j.is_demo, j.summary_json,
       j.error_code, j.created_at, j.updated_at, j.completed_at,
       (SELECT COUNT(*) FROM speakers sp WHERE sp.job_id = j.id) AS speaker_count,
       (SELECT COUNT(*) FROM segments sg WHERE sg.job_id = j.id) AS segment_count
FROM jobs j
"""


def _list_item(row: Any) -> dict[str, Any]:
    completed = row["status"] == "completed"
    summary_source = None
    if completed:
        summary_obj = _parse_summary(row["summary_json"])
        if summary_obj is not None:
            source = summary_obj.get("source")
            summary_source = source if isinstance(source, str) else None
    return {
        "id": row["id"],
        "title": row["title"],
        "original_filename": row["original_filename"],
        "file_ext": row["file_ext"],
        "file_size": row["file_size"],
        "duration_ms": row["duration_ms"],
        "channels": row["channels"],
        "audio_mode": row["audio_mode"],
        "status": row["status"],
        "stage": row["stage"],
        "progress": row["progress"],
        "engine_used": row["engine_used"],
        "is_demo": bool(row["is_demo"]),
        "summary_source": summary_source,
        "error_code": row["error_code"],
        "speaker_count": int(row["speaker_count"]) if completed else 0,
        "segment_count": int(row["segment_count"]) if completed else 0,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "completed_at": row["completed_at"],
    }


def list_jobs(
    data_dir: str | Path,
    *,
    page: int = 1,
    page_size: int = 10,
    status: str | None = None,
    q: str | None = None,
) -> dict[str, Any]:
    where: list[str] = []
    params: list[Any] = []
    if status:
        where.append("j.status = ?")
        params.append(status)
    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        where.append(
            "(j.title LIKE ? ESCAPE '\\' OR j.original_filename LIKE ? ESCAPE '\\' "
            "OR j.transcript_text LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern, pattern, pattern])
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

    with closing(db.connect(data_dir)) as conn:
        total = int(conn.execute(f"SELECT COUNT(*) AS c FROM jobs j{where_sql}", params).fetchone()["c"])
        offset = (page - 1) * page_size
        rows = conn.execute(
            f"{_LIST_SQL}{where_sql} ORDER BY j.created_at DESC, j.id DESC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()
    items = [_list_item(row) for row in rows]
    pages = math.ceil(total / page_size) if total > 0 else 0
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
    }


# ---------------------------------------------------------------------------
# 删除 / 重试 / 改名
# ---------------------------------------------------------------------------
def delete_job(data_dir: str | Path, job_id: str) -> dict[str, Any]:
    with closing(db.connect(data_dir)) as conn:
        with conn:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise AppError("JOB_NOT_FOUND", "任务不存在或已被删除", status_code=404)
            if row["status"] == "processing":
                raise AppError("JOB_BUSY", "任务正在处理中，暂不能删除，请稍后再试", status_code=409)
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM speakers WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
    audio.remove_upload_dir(data_dir, job_id)
    audio.remove_work_dir(data_dir, job_id)
    return {"deleted": True, "job_id": job_id}


def retry_job(data_dir: str | Path, job_id: str) -> dict[str, Any]:
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise AppError("JOB_NOT_FOUND", "任务不存在或已被删除", status_code=404)
            if row["status"] != "failed":
                raise AppError("JOB_NOT_RETRYABLE", "仅失败的任务可以重试", status_code=409)
            conn.execute(
                """
                UPDATE jobs SET
                    status = 'queued', stage = 'queued', stage_message = '已重新排队', progress = 0,
                    error_code = NULL, error_message = NULL, engine_used = NULL, is_demo = 0,
                    started_at = NULL, completed_at = NULL, language = NULL,
                    summary_json = NULL, transcript_text = '', updated_at = ?
                WHERE id = ?
                """,
                (now, job_id),
            )
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM speakers WHERE job_id = ?", (job_id,))
    audio.remove_work_dir(data_dir, job_id)
    return require_job_detail(data_dir, job_id)


def rename_speakers(data_dir: str | Path, job_id: str, patch: Any) -> dict[str, Any]:
    with closing(db.connect(data_dir)) as conn:
        with conn:
            row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise AppError("JOB_NOT_FOUND", "任务不存在或已被删除", status_code=404)
            if row["status"] != "completed":
                raise AppError("JOB_NOT_EDITABLE", "任务完成后才能修改说话人名称", status_code=409)
            existing = {
                r["speaker_id"]
                for r in conn.execute("SELECT speaker_id FROM speakers WHERE job_id = ?", (job_id,)).fetchall()
            }
            seen: set[str] = set()
            validated: list[tuple[str, str]] = []
            for item in patch.speakers:
                sid = item.speaker_id
                if sid in seen:
                    raise AppError("INVALID_SPEAKER", f"说话人重复：{sid}", status_code=422)
                if sid not in existing:
                    raise AppError("INVALID_SPEAKER", f"说话人不存在：{sid}", status_code=422)
                seen.add(sid)
                raw_name = item.name
                name = raw_name.strip()
                has_control = any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_name)
                if has_control or not (1 <= len(name) <= 20):
                    raise AppError(
                        "INVALID_SPEAKER",
                        "说话人名称需为 1–20 个字符，且不能包含换行或控制字符",
                        status_code=422,
                    )
                validated.append((sid, name))
            for sid, name in validated:
                conn.execute(
                    "UPDATE speakers SET name = ? WHERE job_id = ? AND speaker_id = ?",
                    (name, job_id, sid),
                )
        speakers = _speakers_with_counts(conn, job_id)
    return {"job_id": job_id, "speakers": speakers}


# ---------------------------------------------------------------------------
# 统计 / 启动恢复
# ---------------------------------------------------------------------------
def get_stats(data_dir: str | Path) -> dict[str, Any]:
    with closing(db.connect(data_dir)) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total_jobs,
                COALESCE(SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END), 0) AS queued_jobs,
                COALESCE(SUM(CASE WHEN status = 'processing' THEN 1 ELSE 0 END), 0) AS processing_jobs,
                COALESCE(SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), 0) AS completed_jobs,
                COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS failed_jobs,
                COALESCE(SUM(CASE WHEN duration_ms IS NOT NULL THEN duration_ms ELSE 0 END), 0) AS total_duration_ms,
                COALESCE(SUM(CASE WHEN status = 'completed' AND duration_ms IS NOT NULL THEN duration_ms ELSE 0 END), 0) AS completed_duration_ms,
                COALESCE(SUM(CASE WHEN engine_used = 'demo' THEN 1 ELSE 0 END), 0) AS demo_jobs,
                COALESCE(SUM(CASE WHEN engine_used = 'local' THEN 1 ELSE 0 END), 0) AS local_jobs,
                COALESCE(SUM(CASE WHEN engine_used = 'cloud' THEN 1 ELSE 0 END), 0) AS cloud_jobs
            FROM jobs
            """
        ).fetchone()
        total_segments = int(conn.execute("SELECT COUNT(*) AS c FROM segments").fetchone()["c"])
        summary_rows = conn.execute(
            "SELECT summary_json FROM jobs WHERE status = 'completed' AND summary_json IS NOT NULL"
        ).fetchall()
    summary_rule = 0
    summary_llm = 0
    for r in summary_rows:
        obj = _parse_summary(r["summary_json"])
        if obj is None:
            continue
        if obj.get("source") == "rule":
            summary_rule += 1
        elif obj.get("source") == "llm":
            summary_llm += 1
    return {
        "total_jobs": int(row["total_jobs"]),
        "queued_jobs": int(row["queued_jobs"]),
        "processing_jobs": int(row["processing_jobs"]),
        "completed_jobs": int(row["completed_jobs"]),
        "failed_jobs": int(row["failed_jobs"]),
        "total_duration_ms": int(row["total_duration_ms"]),
        "completed_duration_ms": int(row["completed_duration_ms"]),
        "total_segments": total_segments,
        "demo_jobs": int(row["demo_jobs"]),
        "local_jobs": int(row["local_jobs"]),
        "cloud_jobs": int(row["cloud_jobs"]),
        "summary_rule": summary_rule,
        "summary_llm": summary_llm,
        "generated_at": config.utc_now_iso(),
    }


def queue_counts(data_dir: str | Path) -> tuple[int, int]:
    """返回 (queued 任务数, processing 任务数)。"""
    with closing(db.connect(data_dir)) as conn:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END), 0) AS pending,
                   COALESCE(SUM(CASE WHEN status = 'processing' THEN 1 ELSE 0 END), 0) AS processing
            FROM jobs
            """
        ).fetchone()
    return int(row["pending"]), int(row["processing"])


def recover_interrupted_jobs(data_dir: str | Path) -> int:
    """启动恢复：把遗留的 queued/processing 任务置为 failed(INTERRUPTED)，保留 progress。"""
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            cur = conn.execute(
                """
                UPDATE jobs SET
                    status = 'failed', stage = 'failed', stage_message = '服务重启导致任务中断',
                    error_code = 'INTERRUPTED', error_message = '服务重启导致任务中断，请点击重试',
                    completed_at = ?, updated_at = ?
                WHERE status IN ('queued', 'processing')
                """,
                (now, now),
            )
            count = cur.rowcount
    if count:
        logger.info("recovered %d interrupted job(s)", count)
    return int(count)


# ---------------------------------------------------------------------------
# 管线写回辅助（供 pipeline 调用）
# ---------------------------------------------------------------------------
def update_job_fields(
    data_dir: str | Path,
    job_id: str,
    fields: dict[str, Any],
    *,
    require_status: str | None = None,
) -> int:
    """更新指定字段并刷新 updated_at；返回受影响行数（0 表示任务已不存在或状态不符）。"""
    now = config.utc_now_iso()
    sets: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        sets.append(f"{key} = ?")
        params.append(value)
    sets.append("updated_at = ?")
    params.append(now)
    sql = f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?"
    params.append(job_id)
    if require_status is not None:
        sql += " AND status = ?"
        params.append(require_status)
    with closing(db.connect(data_dir)) as conn:
        with conn:
            cur = conn.execute(sql, params)
            return int(cur.rowcount)


def update_progress(data_dir: str | Path, job_id: str, progress: int) -> int:
    """仅推进 progress（要求任务仍在处理中）。"""
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            cur = conn.execute(
                "UPDATE jobs SET progress = ?, updated_at = ? WHERE id = ? AND status = 'processing' AND progress < ?",
                (int(progress), now, job_id, int(progress)),
            )
            return int(cur.rowcount)


def save_transcription(
    data_dir: str | Path,
    job_id: str,
    speakers: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    transcript_text: str,
    *,
    stage: str = "summarizing",
    stage_message: str = "正在生成摘要",
    progress: int = 88,
) -> bool:
    """单事务写入 speakers、segments、transcript_text 并推进阶段；任务不存在返回 False。"""
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            exists = conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if exists is None:
                return False
            conn.execute("DELETE FROM segments WHERE job_id = ?", (job_id,))
            conn.execute("DELETE FROM speakers WHERE job_id = ?", (job_id,))
            for sp in speakers:
                conn.execute(
                    "INSERT INTO speakers (job_id, speaker_id, name, default_name, role, channel) VALUES (?, ?, ?, ?, ?, ?)",
                    (job_id, sp["speaker_id"], sp["name"], sp["default_name"], sp["role"], sp["channel"]),
                )
            for seg in segments:
                conn.execute(
                    "INSERT INTO segments (job_id, idx, start_ms, end_ms, speaker_id, text) VALUES (?, ?, ?, ?, ?, ?)",
                    (job_id, seg["idx"], seg["start_ms"], seg["end_ms"], seg["speaker_id"], seg["text"]),
                )
            conn.execute(
                "UPDATE jobs SET transcript_text = ?, stage = ?, stage_message = ?, progress = ?, updated_at = ? WHERE id = ?",
                (transcript_text, stage, stage_message, int(progress), now, job_id),
            )
    return True


def complete_job(data_dir: str | Path, job_id: str, summary: dict[str, Any], language: str | None) -> bool:
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            cur = conn.execute(
                """
                UPDATE jobs SET
                    status = 'completed', stage = 'done', stage_message = '转写完成', progress = 100,
                    summary_json = ?, language = ?, error_code = NULL, error_message = NULL,
                    completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (json.dumps(summary, ensure_ascii=False), language, now, now, job_id),
            )
            return cur.rowcount > 0


def fail_job(data_dir: str | Path, job_id: str, error_code: str, error_message: str) -> bool:
    """把处理中的任务标记为 failed（保留 progress）；任务已被删除/非处理中返回 False。"""
    message = (error_message or "处理失败，请重试").replace("\r", " ").replace("\n", " ")
    message = " ".join(message.split())
    if len(message) > 300:
        message = message[:300]
    now = config.utc_now_iso()
    with closing(db.connect(data_dir)) as conn:
        with conn:
            cur = conn.execute(
                """
                UPDATE jobs SET
                    status = 'failed', stage = 'failed', error_code = ?, error_message = ?,
                    completed_at = ?, updated_at = ?
                WHERE id = ? AND status IN ('processing', 'queued')
                """,
                (error_code, message, now, now, job_id),
            )
            return cur.rowcount > 0
