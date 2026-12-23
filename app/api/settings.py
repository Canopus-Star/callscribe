"""GET/PUT /api/settings（API §3.2 / §3.3）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..schemas import SettingsUpdate
from ..services import settings_service

router = APIRouter(tags=["settings"])


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    return settings_service.get_public_settings(request.app.state.data_dir)


@router.put("/settings")
def put_settings(payload: SettingsUpdate, request: Request) -> dict[str, Any]:
    return settings_service.update_settings(request.app.state.data_dir, payload)
