"""GET /api/health（API §3.1）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from .. import __version__, config
from ..engines import registry
from ..engines.base import AppSettings
from ..services import audio, job_service, settings_service

router = APIRouter(tags=["health"])


def build_health_payload(data_dir: Any) -> dict[str, Any]:
    settings: AppSettings = settings_service.load_app_settings(data_dir)
    engines = registry.engines_public(settings)
    auto_engine = registry.auto_engine(settings)
    pending, processing = job_service.queue_counts(data_dir)
    llm_configured = settings.llm_configured()
    llm_enabled = bool(settings.llm_enabled)
    return {
        "status": "ok",
        "app": config.APP_NAME,
        "version": __version__,
        "api_version": config.API_VERSION,
        "server_time": config.utc_now_iso(),
        "data_dir": str(data_dir),
        "ffmpeg": audio.ffmpeg_available(),
        "engines": engines,
        "auto_engine": auto_engine,
        "demo_mode": auto_engine == "demo",
        "llm": {
            "configured": llm_configured,
            "enabled": llm_enabled,
            "summary_mode": "llm" if (llm_enabled and llm_configured) else "rule",
        },
        "queue": {
            "pending": pending,
            "processing": processing,
            "max_upload_mb": settings.max_upload_mb,
        },
    }


@router.get("/health")
def get_health(request: Request) -> dict[str, Any]:
    return build_health_payload(request.app.state.data_dir)
