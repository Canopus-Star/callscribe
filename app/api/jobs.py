"""任务相关端点：上传、列表、详情、删除、重试、说话人改名、导出（API §3.4–§3.10）。"""

from __future__ import annotations

import shutil
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response

from .. import config
from ..errors import AppError, UTF8JSONResponse
from ..schemas import DefaultEngineLiteral, LanguageLiteral, SpeakersPatch
from ..services import exporter, job_service, settings_service

router = APIRouter(tags=["jobs"])


def _derive_title(raw_title: str | None, original_filename: str, ext: str) -> str:
    candidate = (raw_title or "").strip()
    if candidate:
        return candidate[: config.TITLE_MAX_LEN]
    base = original_filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if ext and base.lower().endswith(ext):
        base = base[: -len(ext)]
    base = base.strip()[: config.TITLE_MAX_LEN]
    return base or config.DEFAULT_TITLE


@router.post("/jobs", status_code=202)
async def upload_job(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(None),
    engine: DefaultEngineLiteral | None = Form(None),
    language: LanguageLiteral | None = Form(None),
) -> JSONResponse:
    data_dir: Path = request.app.state.data_dir
    settings = settings_service.load_app_settings(data_dir)
    max_upload_mb = settings.max_upload_mb

    original_filename = file.filename or ""
    ext = PurePosixPath(original_filename.replace("\\", "/")).suffix.lower()
    if ext not in config.ALLOWED_EXTENSIONS:
        raise AppError(
            "UNSUPPORTED_FILE_TYPE",
            f"不支持的文件类型：{ext}，请上传 {config.SUPPORTED_EXT_HINT}",
            status_code=415,
        )

    resolved_title = _derive_title(title, original_filename, ext)
    engine_requested = engine or settings.default_engine
    language_requested = language or settings.language

    job_id = uuid4().hex
    upload_dir = data_dir / "uploads" / job_id
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"audio{ext}"
    limit_bytes = max_upload_mb * 1024 * 1024
    total = 0
    try:
        with open(dest, "wb") as fh:
            while True:
                chunk = await file.read(config.UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit_bytes:
                    raise AppError(
                        "FILE_TOO_LARGE",
                        f"文件超过 {max_upload_mb} MB 上限，请压缩或裁剪后重试",
                        status_code=413,
                    )
                fh.write(chunk)
    except AppError:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise
    finally:
        await file.close()

    if total == 0:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise AppError("EMPTY_FILE", "文件为空，无法上传", status_code=400)

    try:
        job_service.create_job(
            data_dir,
            job_id=job_id,
            title=resolved_title,
            original_filename=original_filename,
            file_ext=ext,
            file_size=total,
            stored_path=f"uploads/{job_id}/audio{ext}",
            engine_requested=engine_requested,
            language_requested=language_requested,
        )
    except Exception:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise

    request.app.state.queue.enqueue(job_id)
    detail = job_service.require_job_detail(data_dir, job_id)
    return UTF8JSONResponse(
        status_code=202,
        content=detail,
        headers={"Location": f"/api/jobs/{job_id}"},
    )


@router.get("/jobs")
def list_jobs_endpoint(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=50),
    status: str | None = Query(None),
    q: str | None = Query(None),
) -> dict[str, Any]:
    status_filter: str | None = None
    if status is not None and status != "":
        if status not in config.JOB_STATUS_VALUES:
            raise AppError(
                "VALIDATION_ERROR",
                "请求参数校验失败",
                status_code=422,
                details=[
                    {
                        "field": "status",
                        "reason": "Input should be 'queued', 'processing', 'completed' or 'failed'",
                    }
                ],
            )
        status_filter = status
    keyword = (q or "").strip()
    if len(keyword) > 100:
        raise AppError(
            "VALIDATION_ERROR",
            "请求参数校验失败",
            status_code=422,
            details=[{"field": "q", "reason": "String should have at most 100 characters"}],
        )
    return job_service.list_jobs(
        request.app.state.data_dir,
        page=page,
        page_size=page_size,
        status=status_filter,
        q=keyword or None,
    )


@router.get("/jobs/{job_id}")
def get_job(request: Request, job_id: str) -> dict[str, Any]:
    return job_service.require_job_detail(request.app.state.data_dir, job_id)


@router.delete("/jobs/{job_id}")
def delete_job(request: Request, job_id: str) -> dict[str, Any]:
    return job_service.delete_job(request.app.state.data_dir, job_id)


@router.post("/jobs/{job_id}/retry", status_code=202)
def retry_job(request: Request, job_id: str) -> JSONResponse:
    data_dir = request.app.state.data_dir
    detail = job_service.retry_job(data_dir, job_id)
    request.app.state.queue.enqueue(job_id)
    return UTF8JSONResponse(status_code=202, content=detail, headers={"Location": f"/api/jobs/{job_id}"})


@router.patch("/jobs/{job_id}/speakers")
def patch_speakers(request: Request, job_id: str, payload: SpeakersPatch) -> dict[str, Any]:
    return job_service.rename_speakers(request.app.state.data_dir, job_id, payload)


@router.get("/jobs/{job_id}/export")
def export_job(request: Request, job_id: str, format: str = Query("txt")) -> Response:
    if format not in config.EXPORT_FORMATS:
        raise AppError(
            "INVALID_EXPORT_FORMAT",
            f"不支持的导出格式：{format}（可选：txt、srt、md、docx、json）",
            status_code=400,
        )
    data_dir = request.app.state.data_dir
    detail = job_service.require_job_detail(data_dir, job_id)
    if detail["status"] != "completed":
        raise AppError("EXPORT_NOT_READY", "任务尚未完成，暂不能导出", status_code=409)
    body = exporter.render(detail, format)
    headers = {
        "Content-Disposition": exporter.content_disposition(detail, format),
        "Cache-Control": "no-store",
        "Content-Length": str(len(body)),
    }
    return Response(content=body, media_type=exporter.content_type(format), headers=headers)
