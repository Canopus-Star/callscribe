"""FastAPI 应用工厂与静态资源托管（DESIGN §5.3 / §5.4 / §12）。

    from app.main import create_app
    app = create_app(tmp_path)          # 测试注入临时数据目录
    with TestClient(app) as client:     # 触发 lifespan：启动/停止工作线程
        ...
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, db
from .api import api_router
from .errors import UTF8JSONResponse, is_api_path, register_exception_handlers
from .services import audio, job_service
from .services.queue import JobQueue

logger = logging.getLogger("callscribe")


def _configure_logging() -> None:
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=os.environ.get("CALLSCRIBE_LOG_LEVEL", "INFO").upper(),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )


def create_app(data_dir: str | os.PathLike[str] | None = None) -> FastAPI:
    """创建应用实例；`data_dir` 优先级最高（参数 > CALLSCRIBE_DATA_DIR > <repo>/data）。"""
    _configure_logging()
    resolved = config.resolve_data_dir(data_dir)
    config.ensure_data_dirs(resolved)
    db.init_db(resolved)
    job_service.recover_interrupted_jobs(resolved)

    # 预热缓存：ffmpeg 版本探测（避免首次 /api/health 才启动子进程）与 faster-whisper 导入探测
    try:
        audio.ffmpeg_available()
    except Exception:  # pragma: no cover - 防御性
        logger.debug("ffmpeg warmup failed", exc_info=True)
    try:
        from .engines import local_whisper

        local_whisper._probe_import()
    except Exception:  # pragma: no cover - 防御性
        logger.debug("local engine probe failed", exc_info=True)

    job_queue = JobQueue(resolved)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # 启动恢复（幂等）：把遗留的 queued/processing 任务置为 failed(INTERRUPTED)
        try:
            job_service.recover_interrupted_jobs(resolved)
        except Exception:  # pragma: no cover - 防御性
            logger.exception("recover interrupted jobs failed")
        job_queue.start()
        try:
            yield
        finally:
            job_queue.stop()
            db.close_keeper(resolved)

    app = FastAPI(
        title=config.APP_NAME,
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        default_response_class=UTF8JSONResponse,
    )
    app.state.data_dir = resolved
    app.state.queue = job_queue

    register_exception_handlers(app)

    @app.middleware("http")
    async def _api_no_store(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        if is_api_path(request.url.path):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    def index() -> Any:
        if config.INDEX_HTML.is_file():
            return FileResponse(
                str(config.INDEX_HTML),
                media_type="text/html; charset=utf-8",
                headers={"Cache-Control": "no-cache"},
            )
        return PlainTextResponse("404 Not Found（web/index.html 尚未就绪）", status_code=404)

    # 静态资源：/static/* → web/static/*（目录缺失时不报错，请求返回 404）
    app.mount(
        "/static",
        StaticFiles(directory=str(config.STATIC_DIR), check_dir=False),
        name="static",
    )
    return app


app = create_app()
