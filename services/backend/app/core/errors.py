"""The error envelope shared by every local API response (SLD section 6)."""
from __future__ import annotations

import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

logger = logging.getLogger("trivim.errors")


def error_response(status: int, code: str, message: str, retryable: bool = False) -> JSONResponse:
    correlation_id = str(uuid4())
    logger.warning("request failed status=%s code=%s correlation_id=%s", status, code, correlation_id)
    return JSONResponse(
        {"error": {"code": code, "message": message, "retryable": retryable, "correlation_id": correlation_id, "details": {}}},
        status_code=status,
    )


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def handle_http(_: Request, error: HTTPException) -> JSONResponse:
        detail = error.detail if isinstance(error.detail, dict) else {}
        return error_response(
            error.status_code,
            detail.get("code", "REQUEST_FAILED"),
            detail.get("message", "The request could not be completed."),
            detail.get("retryable", False),
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_: Request, __: RequestValidationError) -> JSONResponse:
        return error_response(422, "INVALID_REQUEST", "The request was not valid.")


def fail(status: int, code: str, message: str, retryable: bool = False) -> HTTPException:
    return HTTPException(status, detail={"code": code, "message": message, "retryable": retryable})
