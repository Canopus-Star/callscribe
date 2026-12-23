"""引擎注册表与解析规则（DESIGN §7.2 / §7.3）。

`get_engine(name)` 为模块级函数并保持可被 monkeypatch（测试可替换引擎实例）。
"""

from __future__ import annotations

from typing import Any

from . import cloud_asr, demo, local_whisper
from .base import AppSettings, EngineStatus

# 类注册表（惰性实例化为单例）
_ENGINE_FACTORIES: dict[str, type] = {
    "demo": demo.DemoEngine,
    "local": local_whisper.LocalWhisperEngine,
    "cloud": cloud_asr.CloudAsrEngine,
}

_ENGINES: dict[str, Any] = {}


def get_engine(name: str) -> Any:
    """返回引擎单例；未知名称抛 KeyError。可被 monkeypatch。"""
    if name not in _ENGINES:
        factory = _ENGINE_FACTORIES.get(name)
        if factory is None:
            raise KeyError(f"unknown engine: {name}")
        _ENGINES[name] = factory()
    return _ENGINES[name]


def _safe_status(engine_name: str, settings: AppSettings) -> EngineStatus:
    """取引擎可用性；任何异常都不让调用方崩溃。"""
    try:
        engine = get_engine(engine_name)
        status = engine.status(settings)
        if not isinstance(status, EngineStatus):
            raise TypeError("status must be EngineStatus")
        return status
    except Exception as exc:  # pragma: no cover - 防御性
        if engine_name == "demo":
            return EngineStatus(
                available=True,
                reason=None,
                message="离线演示引擎可用（生成演示数据，非真实语音识别结果）",
                hint=None,
            )
        return EngineStatus(
            available=False,
            reason="IMPORT_ERROR",
            message=f"引擎 {engine_name} 状态检查失败：{type(exc).__name__}",
            hint="请检查引擎依赖是否安装完整后重启 CallScribe。",
        )


def status_map(settings: AppSettings) -> dict[str, EngineStatus]:
    return {
        "local": _safe_status("local", settings),
        "cloud": _safe_status("cloud", settings),
        "demo": _safe_status("demo", settings),
    }


def resolve_engine(requested: str, settings: AppSettings) -> tuple[str, EngineStatus]:
    """按 DESIGN §7.3 解析实际使用的引擎，返回 (engine_name, EngineStatus)。"""
    if requested != "auto":
        return requested, _safe_status(requested, settings)
    local_status = _safe_status("local", settings)
    if local_status.available:
        return "local", local_status
    cloud_status = _safe_status("cloud", settings)
    if cloud_status.available:
        return "cloud", cloud_status
    return "demo", _safe_status("demo", settings)


def auto_engine(settings: AppSettings) -> str:
    return resolve_engine("auto", settings)[0]


def engines_public(settings: AppSettings) -> dict[str, dict[str, Any]]:
    """API 形状的引擎状态（/api/health 的 engines 与 /api/settings 的 engine_status 完全相同）。"""
    statuses = status_map(settings)

    def _base(st: EngineStatus) -> dict[str, Any]:
        return {
            "available": bool(st.available),
            "reason": st.reason,
            "message": st.message,
            "hint": st.hint,
        }

    local_payload = _base(statuses["local"])
    local_payload["model"] = settings.local_model

    cloud_payload = _base(statuses["cloud"])
    cloud_payload["base_url"] = settings.cloud_asr_base_url
    cloud_payload["model"] = settings.cloud_asr_model

    return {
        "local": local_payload,
        "cloud": cloud_payload,
        "demo": _base(statuses["demo"]),
    }
