"""SQLite 连接管理与 schema 初始化（DESIGN §5.5 / §8）。

Windows + WAL 注意事项：若所有连接都关闭，SQLite 会删除 `-wal`/`-shm` 文件；并发新建连接
时可能出现瞬时 `attempt to write a readonly database`。因此本模块为每个数据目录保留一条
常驻的空闲连接（keeper），在应用关闭（lifespan 结束）时释放。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from . import config

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS jobs (
    id                 TEXT PRIMARY KEY,
    title              TEXT NOT NULL,
    original_filename  TEXT NOT NULL,
    file_ext           TEXT NOT NULL,
    file_size          INTEGER NOT NULL,
    stored_path        TEXT NOT NULL,
    duration_ms        INTEGER,
    channels           INTEGER,
    sample_rate        INTEGER,
    audio_mode         TEXT,
    status             TEXT NOT NULL DEFAULT 'queued',
    stage              TEXT NOT NULL DEFAULT 'queued',
    stage_message      TEXT NOT NULL DEFAULT '排队等待中',
    progress           INTEGER NOT NULL DEFAULT 0,
    engine_requested   TEXT NOT NULL DEFAULT 'auto',
    engine_used        TEXT,
    is_demo            INTEGER NOT NULL DEFAULT 0,
    language           TEXT,
    transcript_text    TEXT NOT NULL DEFAULT '',
    summary_json       TEXT,
    error_code         TEXT,
    error_message      TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    started_at         TEXT,
    completed_at       TEXT
);

CREATE TABLE IF NOT EXISTS speakers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    speaker_id    TEXT NOT NULL,
    name          TEXT NOT NULL,
    default_name  TEXT NOT NULL,
    role          TEXT NOT NULL,
    channel       INTEGER NOT NULL DEFAULT 0,
    UNIQUE (job_id, speaker_id)
);

CREATE TABLE IF NOT EXISTS segments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,
    start_ms    INTEGER NOT NULL,
    end_ms      INTEGER NOT NULL,
    speaker_id  TEXT NOT NULL,
    text        TEXT NOT NULL,
    UNIQUE (job_id, idx)
);

CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_segments_job_idx ON segments (job_id, idx);
CREATE INDEX IF NOT EXISTS idx_speakers_job ON speakers (job_id, speaker_id);
"""

_KEEPERS: dict[str, sqlite3.Connection] = {}
_KEEPERS_LOCK = threading.Lock()


def db_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / "callscribe.db"


def _key(data_dir: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(data_dir)))


def _raw_connect(data_dir: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path(data_dir)), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def ensure_keeper(data_dir: str | Path) -> sqlite3.Connection:
    """确保该数据目录有一条常驻连接（防止 WAL 文件在并发打开时被删除）。"""
    key = _key(data_dir)
    with _KEEPERS_LOCK:
        conn = _KEEPERS.get(key)
        if conn is not None:
            try:
                conn.execute("SELECT 1").fetchone()
                return conn
            except Exception:  # pragma: no cover - keeper 失效则重建
                try:
                    conn.close()
                except Exception:
                    pass
                _KEEPERS.pop(key, None)
        keeper = _raw_connect(data_dir)
        keeper.execute("SELECT 1").fetchone()
        _KEEPERS[key] = keeper
        return keeper


def close_keeper(data_dir: str | Path) -> None:
    """释放常驻连接（应用关闭时调用）。"""
    key = _key(data_dir)
    with _KEEPERS_LOCK:
        conn = _KEEPERS.pop(key, None)
    if conn is not None:
        try:
            conn.close()
        except Exception:  # pragma: no cover
            pass


def close_all_keepers() -> None:
    with _KEEPERS_LOCK:
        conns = list(_KEEPERS.values())
        _KEEPERS.clear()
    for conn in conns:
        try:
            conn.close()
        except Exception:  # pragma: no cover
            pass


def connect(data_dir: str | Path) -> sqlite3.Connection:
    """新建一条短连接并设置 PRAGMA（调用方负责 close）。"""
    ensure_keeper(data_dir)
    return _raw_connect(data_dir)


def init_db(data_dir: str | Path) -> None:
    """建目录、建表、建索引、写入默认设置（仅当对应 key 不存在）。"""
    data_dir = Path(data_dir)
    config.ensure_data_dirs(data_dir)
    now = config.utc_now_iso()
    with closing(connect(data_dir)) as conn:
        conn.executescript(SCHEMA_SQL)
        with conn:
            for key, value in config.DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )
