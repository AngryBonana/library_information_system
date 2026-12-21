import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import (
    BUSINESS_SQLSTATE_MAP,
    STANDARD_SQLSTATE_MAP,
    ApiError,
    error_body,
)

logger = logging.getLogger(__name__)

_HTTP_CODES = {
    400: "bad_request",
    401: "not_authenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
}


def _json_error(
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content=error_body(code, message, details),
        headers=headers,
    )


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return _json_error(exc.status_code, exc.code, exc.message, exc.details, exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "loc": list(err.get("loc", [])),
                "msg": err.get("msg", ""),
                "type": err.get("type", ""),
            }
            for err in exc.errors()
        ]
        return _json_error(422, "validation_error", "Ошибка валидации запроса", details)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = _HTTP_CODES.get(exc.status_code, "http_error")
        default_messages = {
            401: "Требуется аутентификация",
            403: "Недостаточно прав",
            404: "Ресурс не найден",
            405: "Метод не поддерживается",
        }
        message = default_messages.get(exc.status_code)
        if message is None:
            message = exc.detail if isinstance(exc.detail, str) else "Ошибка запроса"
        return _json_error(exc.status_code, code, message, headers=getattr(exc, "headers", None))

    @app.exception_handler(DBAPIError)
    async def database_error_handler(_: Request, exc: DBAPIError) -> JSONResponse:
        orig = exc.orig
        sqlstate = getattr(orig, "sqlstate", None)
        diag = getattr(orig, "diag", None)
        constraint = getattr(diag, "constraint_name", None)

        mapped = BUSINESS_SQLSTATE_MAP.get(sqlstate) if sqlstate else None
        if mapped is None and sqlstate:
            mapped = STANDARD_SQLSTATE_MAP.get(sqlstate)

        if mapped is not None:
            status_code, code, message = mapped
            details = {"constraint": constraint} if constraint else None
            return _json_error(status_code, code, message, details)

        logger.exception("Необработанная ошибка БД (sqlstate=%s)", sqlstate)
        return _json_error(500, "database_error", "Внутренняя ошибка базы данных")
