"""设置读写、校验与 API Key 掩码（DESIGN §8.1 / §8.2 / API §3.2 / §3.3）。"""

from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from .. import config, db
from ..engines import registry
from ..engines.base import AppSettings
from ..errors import AppError
from ..schemas import SettingsUpdate


def _validation_error(field: str, reason: str) -> AppError:
    return AppError(
        "VALIDATION_ERROR",
        "请求参数校验失败",
        status_code=422,
        details=[{"field": field, "reason": reason}],
    )


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def validate_base_url(value: str, field: str) -> str:
    v = value.strip()
    if v == "":
        return ""
    if not (v.startswith("http://") or v.startswith("https://")):
        raise _validation_error(field, "请输入以 http:// 或 https:// 开头的地址")
    v = v.rstrip("/")
    if not (v.startswith("http://") or v.startswith("https://")):
        raise _validation_error(field, "请输入以 http:// 或 https:// 开头的地址")
    if len(v) > 300:
        raise _validation_error(field, "地址长度不能超过 300 个字符")
    if _has_control_chars(v):
        raise _validation_error(field, "地址不能包含换行或控制字符")
    return v


def validate_model(value: str, field: str) -> str:
    v = value.strip()
    if not v:
        raise _validation_error(field, "请填写模型名称")
    if len(v) > 100:
        raise _validation_error(field, "模型名称长度不能超过 100 个字符")
    if _has_control_chars(v):
        raise _validation_error(field, "模型名称不能包含换行或控制字符")
    return v


def validate_api_key(value: str, field: str) -> str:
    v = value.strip()
    if not v or len(v) > 512:
        raise _validation_error(field, "API Key 需为 1–512 个字符")
    if _has_control_chars(v):
        raise _validation_error(field, "API Key 不能包含换行或控制字符")
    return v


def _read_raw(conn: Any) -> tuple[dict[str, Any], str]:
    raw: dict[str, Any] = dict(config.DEFAULT_SETTINGS)
    updated_at: str | None = None
    rows = conn.execute("SELECT key, value, updated_at FROM settings").fetchall()
    for row in rows:
        key = row["key"]
        try:
            value = json.loads(row["value"])
        except (TypeError, ValueError):
            value = row["value"]
        if key in config.DEFAULT_SETTINGS:
            raw[key] = value
        stamp = row["updated_at"]
        if stamp and (updated_at is None or stamp > updated_at):
            updated_at = stamp
    if updated_at is None:
        updated_at = config.utc_now_iso()
    # 类型归一
    raw["default_engine"] = str(raw["default_engine"])
    raw["language"] = str(raw["language"])
    raw["local_model"] = str(raw["local_model"])
    raw["cloud_asr_base_url"] = str(raw["cloud_asr_base_url"] or "")
    raw["cloud_asr_api_key"] = str(raw["cloud_asr_api_key"] or "")
    raw["cloud_asr_model"] = str(raw["cloud_asr_model"] or "")
    raw["llm_enabled"] = bool(raw["llm_enabled"])
    raw["llm_base_url"] = str(raw["llm_base_url"] or "")
    raw["llm_api_key"] = str(raw["llm_api_key"] or "")
    raw["llm_model"] = str(raw["llm_model"] or "")
    try:
        raw["max_upload_mb"] = int(raw["max_upload_mb"])
    except (TypeError, ValueError):
        raw["max_upload_mb"] = int(config.DEFAULT_SETTINGS["max_upload_mb"])
    return raw, updated_at


def _to_app_settings(raw: dict[str, Any], updated_at: str, data_dir: str | Path) -> AppSettings:
    return AppSettings(
        default_engine=raw["default_engine"],
        language=raw["language"],
        local_model=raw["local_model"],
        cloud_asr_base_url=raw["cloud_asr_base_url"],
        cloud_asr_api_key=raw["cloud_asr_api_key"],
        cloud_asr_model=raw["cloud_asr_model"],
        llm_enabled=raw["llm_enabled"],
        llm_base_url=raw["llm_base_url"],
        llm_api_key=raw["llm_api_key"],
        llm_model=raw["llm_model"],
        max_upload_mb=raw["max_upload_mb"],
        updated_at=updated_at,
        data_dir=Path(data_dir),
    )


def load_app_settings(data_dir: str | Path) -> AppSettings:
    """读取完整设置（含密钥明文，内部使用，绝不直接返回给客户端）。"""
    data_dir = Path(data_dir)
    with closing(db.connect(data_dir)) as conn:
        raw, updated_at = _read_raw(conn)
    return _to_app_settings(raw, updated_at, data_dir)


def _build_public(raw: dict[str, Any], updated_at: str, data_dir: str | Path) -> dict[str, Any]:
    app_settings = _to_app_settings(raw, updated_at, data_dir)
    cloud_key = app_settings.cloud_asr_api_key
    llm_key = app_settings.llm_api_key
    return {
        "default_engine": app_settings.default_engine,
        "language": app_settings.language,
        "local_model": app_settings.local_model,
        "cloud_asr": {
            "base_url": app_settings.cloud_asr_base_url,
            "model": app_settings.cloud_asr_model,
            "api_key_set": bool(cloud_key),
            "api_key_masked": config.mask_key(cloud_key),
        },
        "llm": {
            "enabled": app_settings.llm_enabled,
            "base_url": app_settings.llm_base_url,
            "model": app_settings.llm_model,
            "api_key_set": bool(llm_key),
            "api_key_masked": config.mask_key(llm_key),
        },
        "max_upload_mb": app_settings.max_upload_mb,
        "updated_at": updated_at,
        "options": {
            "default_engine": list(config.ENGINE_VALUES),
            "language": list(config.LANGUAGE_VALUES),
            "local_model": list(config.LOCAL_MODEL_VALUES),
        },
        "engine_status": registry.engines_public(app_settings),
    }


def get_public_settings(data_dir: str | Path) -> dict[str, Any]:
    data_dir = Path(data_dir)
    with closing(db.connect(data_dir)) as conn:
        raw, updated_at = _read_raw(conn)
    return _build_public(raw, updated_at, data_dir)


def update_settings(data_dir: str | Path, payload: SettingsUpdate) -> dict[str, Any]:
    """部分更新设置；仅覆盖请求体中出现且合法的字段（整体单事务）。"""
    data_dir = Path(data_dir)
    now = config.utc_now_iso()
    updates: dict[str, Any] = {}
    present = payload.model_fields_set

    if "default_engine" in present and payload.default_engine is not None:
        updates["default_engine"] = payload.default_engine
    if "language" in present and payload.language is not None:
        updates["language"] = payload.language
    if "local_model" in present and payload.local_model is not None:
        updates["local_model"] = payload.local_model
    if "max_upload_mb" in present and payload.max_upload_mb is not None:
        updates["max_upload_mb"] = int(payload.max_upload_mb)

    if payload.cloud_asr is not None:
        c = payload.cloud_asr
        c_present = c.model_fields_set
        if "base_url" in c_present and c.base_url is not None:
            updates["cloud_asr_base_url"] = validate_base_url(c.base_url, "cloud_asr.base_url")
        if "model" in c_present and c.model is not None:
            updates["cloud_asr_model"] = validate_model(c.model, "cloud_asr.model")
        if "api_key" in c_present and c.api_key is not None:
            updates["cloud_asr_api_key"] = "" if c.api_key == "" else validate_api_key(c.api_key, "cloud_asr.api_key")

    if payload.llm is not None:
        m = payload.llm
        m_present = m.model_fields_set
        if "enabled" in m_present and m.enabled is not None:
            updates["llm_enabled"] = bool(m.enabled)
        if "base_url" in m_present and m.base_url is not None:
            updates["llm_base_url"] = validate_base_url(m.base_url, "llm.base_url")
        if "model" in m_present and m.model is not None:
            updates["llm_model"] = validate_model(m.model, "llm.model")
        if "api_key" in m_present and m.api_key is not None:
            updates["llm_api_key"] = "" if m.api_key == "" else validate_api_key(m.api_key, "llm.api_key")

    with closing(db.connect(data_dir)) as conn:
        with conn:
            for key, value in updates.items():
                conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value, ensure_ascii=False), now),
                )
            if not updates:
                # 空保存也刷新「最后保存时间」
                conn.execute("UPDATE settings SET updated_at = ?", (now,))
    return get_public_settings(data_dir)
