"""FastAPI application, routes, and envelope exception handlers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import ACTIONS_LOG_PATH, DATA_DIR, DB_PATH, get_port
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.load import load_all
from app.envelope import ErrorCode, ToolError, error_response, ok_response
from app.tools import TOOLS, ToolSpec, execute_tool


class ToolCallRequest(BaseModel):
    """Standard request body for POST /tools/<name>."""

    model_config = ConfigDict(extra="forbid")

    caller_id: str
    role: str
    args: dict[str, Any] = Field(default_factory=dict)


def _format_validation_error(exc: RequestValidationError | ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(item) for item in err.get("loc", ()))
        msg = err.get("msg", "Invalid input")
        parts.append(f"{loc}: {msg}" if loc else str(msg))
    return "; ".join(parts) if parts else "Invalid request"


def _clear_action_log(actions_log_path: Path) -> None:
    if actions_log_path.exists():
        actions_log_path.unlink()


def _register_exception_handlers(app: FastAPI) -> None:
    # REQ-4.2: validation failures map to 400 invalid_request rather than FastAPI's default 422.
    @app.exception_handler(ToolError)
    async def _handle_tool_error(_request: Request, exc: ToolError) -> JSONResponse:
        return error_response(exc.code, exc.message, status_code=exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def _handle_request_validation(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return error_response(
            ErrorCode.INVALID_REQUEST, _format_validation_error(exc)
        )

    @app.exception_handler(ValidationError)
    async def _handle_pydantic_validation(
        _request: Request, exc: ValidationError
    ) -> JSONResponse:
        return error_response(
            ErrorCode.INVALID_REQUEST, _format_validation_error(exc)
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        _request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return error_response(
            ErrorCode.INVALID_REQUEST,
            str(exc.detail),
            status_code=exc.status_code,
        )

    @app.exception_handler(Exception)
    async def _handle_unexpected(_request: Request, _exc: Exception) -> JSONResponse:
        return error_response(
            ErrorCode.INVALID_REQUEST, "Internal server error", status_code=500
        )


def _make_tool_endpoint(
    spec: ToolSpec,
    session_factory: sessionmaker[OrmSession],
    data_dir: Path,
    actions_log_path: Path,
) -> Callable[[ToolCallRequest], JSONResponse]:
    def _endpoint(payload: ToolCallRequest) -> JSONResponse:
        with session_factory() as db:
            data = execute_tool(
                spec,
                db=db,
                caller_id=payload.caller_id,
                role=payload.role,
                raw_args=payload.args,
                data_dir=data_dir,
                actions_log_path=actions_log_path,
            )
            return ok_response(data)

    _endpoint.__name__ = f"call_{spec.name}"
    return _endpoint


def _register_routes(
    app: FastAPI,
    session_factory: sessionmaker[OrmSession],
    data_dir: Path,
    actions_log_path: Path,
) -> None:
    @app.get("/tools")
    def list_tools() -> JSONResponse:
        tools_payload = [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.args_model.model_json_schema(by_alias=True),
            }
            for spec in TOOLS.values()
        ]
        return ok_response({"tools": tools_payload})

    @app.post("/reset")
    def reset_state() -> JSONResponse:
        report = load_all(session_factory, data_dir)
        _clear_action_log(actions_log_path)
        return ok_response({"reset": True, "counts": report.counts})

    for spec in TOOLS.values():
        app.add_api_route(
            f"/tools/{spec.name}",
            _make_tool_endpoint(spec, session_factory, data_dir, actions_log_path),
            methods=["POST"],
        )

    @app.post("/tools/{tool_name}")
    def unknown_tool(tool_name: str) -> JSONResponse:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Unknown tool: {tool_name}",
            status_code=404,
        )


def create_app(
    *,
    db_path: Path = DB_PATH,
    data_dir: Path = DATA_DIR,
    actions_log_path: Path = ACTIONS_LOG_PATH,
) -> FastAPI:
    """Create the FastAPI app wired to the SQLite session factory and tools."""
    session_factory = get_session_factory(db_path)

    @asynccontextmanager
    async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
        load_all(session_factory, data_dir)
        try:
            yield
        finally:
            dispose_session_factory(session_factory)

    app = FastAPI(title="Alcovia Assistant Tools", lifespan=_lifespan)
    _register_exception_handlers(app)
    _register_routes(app, session_factory, data_dir, actions_log_path)
    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=get_port(), workers=1)
