"""Unit tests for app.envelope response shapes and status mapping."""

from __future__ import annotations

import json

import pytest

from app.config import DATA_DIR
from app.envelope import (
    ERROR_STATUS_CODES,
    ErrorCode,
    ErrorEnvelope,
    SuccessEnvelope,
    ToolError,
    error_response,
    ok_response,
    status_for_error,
)


def test_error_code_enum_and_status_mapping() -> None:
    assert list(ErrorCode) == [
        ErrorCode.FORBIDDEN,
        ErrorCode.NOT_FOUND,
        ErrorCode.INVALID_REQUEST,
        ErrorCode.NEEDS_CLARIFICATION,
    ]
    assert set(ERROR_STATUS_CODES.keys()) == set(ErrorCode)
    assert status_for_error(ErrorCode.INVALID_REQUEST) == 400
    assert status_for_error(ErrorCode.FORBIDDEN) == 403
    assert status_for_error(ErrorCode.NOT_FOUND) == 404
    assert status_for_error(ErrorCode.NEEDS_CLARIFICATION) == 422


@pytest.mark.parametrize(
    ("code", "expected_status"),
    [
        (ErrorCode.INVALID_REQUEST, 400),
        (ErrorCode.FORBIDDEN, 403),
        (ErrorCode.NOT_FOUND, 404),
        (ErrorCode.NEEDS_CLARIFICATION, 422),
    ],
)
def test_error_response_shape_and_status(code: ErrorCode, expected_status: int) -> None:
    response = error_response(code, "Something went wrong")
    assert response.status_code == expected_status
    body = json.loads(bytes(response.body).decode("utf-8"))
    assert body == {
        "ok": False,
        "error": {"code": code.value, "message": "Something went wrong"},
    }
    parsed = ErrorEnvelope.model_validate(body)
    assert parsed.ok is False
    assert parsed.error.code == code


def test_error_response_allows_explicit_status_override() -> None:
    # Unknown tool name maps to HTTP 404 with error.code == invalid_request.
    response = error_response(
        ErrorCode.INVALID_REQUEST, "Unknown tool: foo", status_code=404
    )
    assert response.status_code == 404
    body = json.loads(bytes(response.body).decode("utf-8"))
    assert body == {
        "ok": False,
        "error": {"code": "invalid_request", "message": "Unknown tool: foo"},
    }


def test_tool_error_defaults_and_override() -> None:
    err = ToolError(ErrorCode.FORBIDDEN, "Not allowed")
    assert err.status_code == 403
    assert err.code == ErrorCode.FORBIDDEN
    assert err.message == "Not allowed"

    override = ToolError(ErrorCode.INVALID_REQUEST, "Unknown tool", status_code=404)
    assert override.status_code == 404


def test_ok_response_matches_sample_calls_format() -> None:
    sample_calls = json.loads(
        (DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
    )
    assert len(sample_calls) == 8
    for entry in sample_calls:
        expected = entry["response"]
        envelope = SuccessEnvelope.model_validate(expected)
        response = ok_response(envelope.data)
        assert response.status_code == 200
        body = json.loads(bytes(response.body).decode("utf-8"))
        assert body == expected
