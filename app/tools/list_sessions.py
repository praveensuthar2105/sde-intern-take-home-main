"""Handler and description for the list_sessions tool."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.config import UTC, format_ist, get_now
from app.db.tables import Session, SessionStatus
from app.tools.context import ToolContext

LIST_SESSIONS_DESCRIPTION = (
    "List mentor sessions for a student, sorted earliest start time first in IST (+05:30). "
    "Call this when asked about upcoming or past sessions, session timings, mentor names, or summaries; "
    "do not call this to move a session (use reschedule_session). "
    "Arguments: `student_id` (required, e.g. \"ST001\"); optional `status` (`\"upcoming\"`, `\"past\"`, or omitted for all). "
    "How to read output: `status` is as recorded (`scheduled`, `completed`, `cancelled`). "
    "A session with `start` before the current time is treated as past even if `status` is still `scheduled` "
    "(its outcome has not been confirmed in the sheet yet). `summary` is the family-facing summary (`null` if absent). "
    "Internal fields (`internal_note`, `mentor_id`) are returned only to coaches and hidden from teens and parents. "
    "Errors: `forbidden` (403) for unauthorized caller or student; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) for invalid `status`."
)


class ListSessionsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST001".'
    )
    status: Literal["upcoming", "past"] | None = Field(
        default=None,
        description='Optional filter: "upcoming", "past", or omit for all sessions.',
    )


def serialise_session(session: Session, *, include_coach_fields: bool) -> dict[str, Any]:
    """Serialise a session with IST start time, hiding coach-only fields from families."""
    item: dict[str, Any] = {
        "session_id": session.session_id,
        "student_id": session.student_id,
        "type": session.type,
        "mentor_name": session.mentor_name,
        "start": format_ist(session.start),
        "duration_min": session.duration_min,
        "status": session.status.value,
        "summary": session.summary_for_family,
    }
    if include_coach_fields:
        item["mentor_id"] = session.mentor_id
        item["internal_note"] = session.internal_note
    return item


def handle_list_sessions(ctx: ToolContext, args: ListSessionsArgs) -> dict[str, Any]:
    """Return sessions for the authorized student filtered by upcoming/past."""
    student_id = ctx.target_student_id
    now_naive_utc = get_now(ctx.data_dir).astimezone(UTC).replace(tzinfo=None)

    stmt = (
        select(Session)
        .where(Session.student_id == student_id)
        .order_by(Session.start.asc(), Session.session_id.asc())
    )
    sessions = list(ctx.db.scalars(stmt))

    if args.status == "upcoming":
        sessions = [
            s
            for s in sessions
            if s.start > now_naive_utc and s.status == SessionStatus.SCHEDULED
        ]
    elif args.status == "past":
        # REQ-5.3.3: past-dated scheduled sessions (e.g. S006) are classified as past without mutating status.
        sessions = [s for s in sessions if s.start <= now_naive_utc]

    include_coach_fields = ctx.scope.can_view_coach_only_fields
    return {
        "sessions": [
            serialise_session(s, include_coach_fields=include_coach_fields)
            for s in sessions
        ]
    }
