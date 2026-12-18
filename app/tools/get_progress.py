"""Handler and description for the get_progress tool."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db.tables import ProgressLog
from app.envelope import ErrorCode, ToolError
from app.tools.context import ToolContext

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

GET_PROGRESS_DESCRIPTION = (
    "Fetch dated coach progress log entries for a student, sorted earliest date first. "
    "Call this when asked how a student has been doing over a period or for recent progress notes; "
    "do not call this for milestone due dates (use get_roadmap). "
    "Arguments: `student_id` (required, e.g. \"ST012\"); optional inclusive `from` and `to` dates "
    "(YYYY-MM-DD, e.g. \"2026-11-01\" and \"2026-12-21\"). "
    "How to read output: `date` is YYYY-MM-DD; entries reflect dated coach observations and may be more recent "
    "than the roadmap's `updated_at`. `logged_by` is shown only to coaches and omitted for teens and parents. "
    "Errors: `forbidden` (403) for unauthorized caller or student; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) if `from` or `to` is invalid or `from` is after `to`."
)


class GetProgressArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST012".'
    )
    from_date: str | None = Field(
        default=None,
        alias="from",
        description='Optional inclusive start date in YYYY-MM-DD format, e.g. "2026-11-01".',
    )
    to_date: str | None = Field(
        default=None,
        alias="to",
        description='Optional inclusive end date in YYYY-MM-DD format, e.g. "2026-12-21".',
    )


def _parse_bound(raw: str | None, label: str) -> date | None:
    # Request date filters require YYYY-MM-DD (unlike data ingestion, which accepts DD/MM/YYYY).
    if raw is None:
        return None
    stripped = raw.strip()
    if not _ISO_DATE_RE.fullmatch(stripped):
        raise ToolError(
            ErrorCode.INVALID_REQUEST, f"Invalid {label} date (expected YYYY-MM-DD): {raw!r}"
        )
    try:
        return date.fromisoformat(stripped)
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST, f"Invalid {label} date: {raw!r}"
        ) from exc


def handle_get_progress(ctx: ToolContext, args: GetProgressArgs) -> dict[str, Any]:
    """Return inclusive date-filtered progress logs sorted earliest first."""
    student_id = ctx.target_student_id
    start_date = _parse_bound(args.from_date, "from")
    end_date = _parse_bound(args.to_date, "to")
    if start_date is not None and end_date is not None and start_date > end_date:
        raise ToolError(
            ErrorCode.INVALID_REQUEST, "'from' date must not be after 'to' date"
        )

    stmt = select(ProgressLog).where(ProgressLog.student_id == student_id)
    if start_date is not None:
        stmt = stmt.where(ProgressLog.date >= start_date)
    if end_date is not None:
        stmt = stmt.where(ProgressLog.date <= end_date)
    stmt = stmt.order_by(ProgressLog.date.asc(), ProgressLog.log_id.asc())

    # REQ-7.2: logged_by identifies coach attribution and is omitted for teen/parent callers.
    include_coach_fields = ctx.scope.can_view_coach_only_fields
    entries: list[dict[str, Any]] = []
    for log in ctx.db.scalars(stmt):
        item: dict[str, Any] = {
            "log_id": log.log_id,
            "student_id": log.student_id,
            "date": log.date.isoformat(),
            "text": log.text,
        }
        if include_coach_fields:
            item["logged_by"] = log.logged_by
        entries.append(item)
    return {"entries": entries}
