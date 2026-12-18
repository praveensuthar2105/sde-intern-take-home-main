"""Single source of truth for API response envelopes and error-to-HTTP mapping."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from fastapi.responses import JSONResponse
from pydantic import BaseModel


class ErrorCode(StrEnum):
    """Canonical error codes returned to callers."""

    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    INVALID_REQUEST = "invalid_request"
    NEEDS_CLARIFICATION = "needs_clarification"


ERROR_STATUS_CODES: dict[ErrorCode, int] = {
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.NEEDS_CLARIFICATION: 422,
}


def status_for_error(code: ErrorCode) -> int:
    """Return the canonical HTTP status code for an ErrorCode."""
    return ERROR_STATUS_CODES[code]


class ErrorDetail(BaseModel):
    code: ErrorCode
    message: str


class SuccessEnvelope(BaseModel):
    ok: Literal[True] = True
    data: dict[str, Any]


class ErrorEnvelope(BaseModel):
    ok: Literal[False] = False
    error: ErrorDetail


class ToolError(Exception):
    """Domain or validation error mapped to the standard error envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_for_error(code) if status_code is None else status_code


def ok_response(data: dict[str, Any], status_code: int = 200) -> JSONResponse:
    """Build a JSONResponse wrapping data in the success envelope."""
    payload = SuccessEnvelope(data=data).model_dump(mode="json")
    return JSONResponse(status_code=status_code, content=payload)


def error_response(
    code: ErrorCode,
    message: str,
    *,
    status_code: int | None = None,
) -> JSONResponse:
    """Build a JSONResponse wrapping an error in the error envelope."""
    resolved_status = status_for_error(code) if status_code is None else status_code
    payload = ErrorEnvelope(error=ErrorDetail(code=code, message=message)).model_dump(
        mode="json"
    )
    return JSONResponse(status_code=resolved_status, content=payload)
