"""API 路由汇总：/api/health、/api/settings、/api/jobs*、/api/stats。"""

from fastapi import APIRouter

from . import health, jobs, settings, stats

api_router = APIRouter(prefix="/api")
api_router.include_router(health.router)
api_router.include_router(settings.router)
api_router.include_router(jobs.router)
api_router.include_router(stats.router)
