"""GET /api/stats（API §3.11）。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..services import job_service

router = APIRouter(tags=["stats"])


@router.get("/stats")
def get_stats(request: Request) -> dict[str, Any]:
    return job_service.get_stats(request.app.state.data_dir)
