"""统一错误类型与异常处理器（DESIGN §9 / API §2）。"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("callscribe.errors")


class UTF8JSONResponse(JSONResponse):
    """统一 JSON 响应：Content-Type 固定为 `application/json; charset=utf-8`（API §0）。"""

    media_type = "application/json; charset=utf-8"


def is_api_path(path: str) -> bool:
    """仅 `/api` 本身或 `/api/...` 视为 API 路径（`/apifoo` 等按非 API 静态路径处理）。"""
    return path == "/api" or path.startswith("/api/")


class AppError(Exception):
    """业务错误：会被统一错误体处理器转换为 JSON 响应。

    在后台任务（pipeline）中也被复用为「任务级错误」：此时 code/message 会写入
    jobs.error_code / jobs.error_message，status_code 不参与 HTTP 响应。
    """

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    return {"error": {"code": code, "message": message, "details": details}}


def _error_response(status_code: int, code: str, message: str, details: Any = None) -> JSONResponse:
    return UTF8JSONResponse(
        status_code=status_code,
        content=error_body(code, message, details),
        headers={"Cache-Control": "no-store"},
    )


def _format_validation_details(exc: RequestValidationError) -> list[dict[str, str]]:
    details: list[dict[str, str]] = []
    for err in exc.errors():
        loc = list(err.get("loc") or ())
        # 去掉 body/query/path/form 前缀，仅保留字段路径
        if loc and loc[0] in ("body", "query", "path", "form", "header", "cookie"):
            loc = loc[1:]
        field = ".".join(str(part) for part in loc) if loc else "request"
        reason = str(err.get("msg") or "invalid value")
        details.append({"field": field, "reason": reason})
    return details


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return _error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse | PlainTextResponse:
        path = request.url.path
        status_code = exc.status_code
        if is_api_path(path):
            if status_code == 404:
                return _error_response(404, "NOT_FOUND", "接口不存在")
            if status_code == 405:
                return _error_response(405, "METHOD_NOT_ALLOWED", "请求方法不被允许")
            if status_code == 503:
                return _error_response(503, "SERVICE_UNAVAILABLE", "服务暂不可用，请稍后重试")
            if status_code == 400:
                return _error_response(400, "BAD_REQUEST", "请求参数不合法")
            if status_code == 422:
                return _error_response(422, "VALIDATION_ERROR", "请求参数校验失败")
            if status_code < 500:
                return _error_response(status_code, "BAD_REQUEST", "请求不合法")
            return _error_response(500, "INTERNAL_ERROR", "服务器内部错误，请稍后重试")
        # 非 /api：静态站点路径，返回最简纯文本
        if status_code == 404:
            return PlainTextResponse("404 Not Found", status_code=404)
        if status_code == 405:
            return PlainTextResponse("405 Method Not Allowed", status_code=405)
        return PlainTextResponse(f"{status_code} Error", status_code=status_code)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_response(422, "VALIDATION_ERROR", "请求参数校验失败", _format_validation_details(exc))

    @app.exception_handler(Exception)
    async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return _error_response(500, "INTERNAL_ERROR", "服务器内部错误，请稍后重试")
