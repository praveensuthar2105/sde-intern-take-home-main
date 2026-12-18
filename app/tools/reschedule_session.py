"""Handler and description for the reschedule_session tool."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.config import (
    IST,
    MONTHLY_RESCHEDULE_CAP,
    RESCHEDULE_NOTICE_HOURS,
    UTC,
    WINTER_BREAK_END,
    WINTER_BREAK_START,
    format_ist,
    get_now,
)
from app.db.tables import Session, SessionStatus, StudentStatus
from app.envelope import ErrorCode, ToolError
from app.tools.action_log import (
    ACTION_LOCK,
    append_action_log,
    count_monthly_reschedules,
)
from app.tools.context import ToolContext
from app.tools.list_sessions import serialise_session

RESCHEDULE_SESSION_DESCRIPTION = (
    "Move an upcoming scheduled session to a new date and time and record the action. "
    "Call this only when the caller asks to move a specific scheduled session; "
    "do not call this for completed or cancelled sessions or for paused students. "
    "Arguments: `session_id` (e.g. \"S005\") and `new_datetime` (ISO-8601 with explicit timezone offset, "
    "e.g. \"2026-12-28T17:30:00+05:30\"). "
    "Policy rules: at least 12 hours' notice before original start, max 3 reschedules per student per calendar month (IST), "
    "and target dates cannot fall in the winter break (30 Dec to 3 Jan inclusive). "
    "Output: returns the updated `session` object with `start` in IST (+05:30) and family-facing `summary`. "
    "Errors: `needs_clarification` (422) if `new_datetime` lacks an offset—ask the user for timezone; "
    "`forbidden` (403) if unauthorized; `not_found` (404) if session_id does not exist; "
    "`invalid_request` (400) if notice, cap, winter break, status, or paused-student rule blocks the move."
)


class RescheduleSessionArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(
        description='Canonical session ID of a scheduled session, e.g. "S005".'
    )
    new_datetime: str = Field(
        description='New start time as ISO-8601 string with explicit offset, e.g. "2026-12-28T17:30:00+05:30".'
    )


def _validate_target_datetime(raw: str, now_utc: datetime) -> datetime:
    cleaned = raw.strip()
    if not cleaned:
        raise ToolError(ErrorCode.INVALID_REQUEST, "new_datetime must not be empty")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST, f"Invalid ISO-8601 datetime: {raw!r}"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        # REQ-5.6: prompt caller for timezone clarification instead of assuming IST or UTC.
        raise ToolError(
            ErrorCode.NEEDS_CLARIFICATION,
            "new_datetime must include a timezone offset (e.g. +05:30 or Z).",
        )
    target_utc = parsed.astimezone(UTC)
    if target_utc <= now_utc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            "new_datetime must be in the future.",
        )
    # Winter break covers 30 Dec to 3 Jan IST inclusive (F016, S068); moving *off* 3 Jan stays allowed.
    target_date_ist = target_utc.astimezone(IST).date()
    if WINTER_BREAK_START <= target_date_ist <= WINTER_BREAK_END:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            "Cannot reschedule into the winter break (30 December to 3 January inclusive).",
        )
    return target_utc


def _validate_session_eligible(session: Session, now_utc: datetime) -> datetime:
    # REQ-5.6.5: paused students (e.g. ST013) stay readable but cannot reschedule sessions.
    if session.student.status == StudentStatus.PAUSED:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Cannot reschedule sessions while student {session.student_id} is paused.",
        )
    if session.status != SessionStatus.SCHEDULED:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Only scheduled sessions can be rescheduled; session {session.session_id} is {session.status.value}.",
        )
    # F017 / S007: notice is measured strictly from the original session start time.
    orig_start_utc = session.start.replace(tzinfo=UTC)
    if orig_start_utc - now_utc < timedelta(hours=RESCHEDULE_NOTICE_HOURS):
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"Sessions require at least {RESCHEDULE_NOTICE_HOURS} hours' notice before the original start time.",
        )
    return orig_start_utc


def _apply_reschedule_and_log(
    ctx: ToolContext,
    session: Session,
    now_utc: datetime,
    orig_start_utc: datetime,
    target_utc: datetime,
) -> None:
    now_ist = now_utc.astimezone(IST)
    with ACTION_LOCK:
        # Monthly cap counts prior successful reschedules in the action's IST calendar month.
        used = count_monthly_reschedules(
            ctx.actions_log_path, session.student_id, now_ist.year, now_ist.month
        )
        if used >= MONTHLY_RESCHEDULE_CAP:
            raise ToolError(
                ErrorCode.INVALID_REQUEST,
                f"Monthly reschedule limit ({MONTHLY_RESCHEDULE_CAP}) reached for student {session.student_id}.",
            )
        session.start = target_utc.replace(tzinfo=None)
        ctx.db.commit()
        append_action_log(
            ctx.actions_log_path,
            {
                "timestamp": format_ist(now_ist),
                "tool": "reschedule_session",
                "caller_id": ctx.scope.caller_id,
                "role": ctx.scope.role.value,
                "student_id": session.student_id,
                "details": {
                    "session_id": session.session_id,
                    "old_start": format_ist(orig_start_utc),
                    "new_start": format_ist(target_utc),
                },
            },
        )


def handle_reschedule_session(
    ctx: ToolContext, args: RescheduleSessionArgs
) -> dict[str, Any]:
    """Validate reschedule policy rules, update SQL session start, and log action."""
    session = ctx.db.get(Session, ctx.target_session_id)
    assert session is not None  # check_access already verified the target session exists.
    now_utc = get_now(ctx.data_dir).astimezone(UTC)
    orig_start_utc = _validate_session_eligible(session, now_utc)
    target_utc = _validate_target_datetime(args.new_datetime, now_utc)
    _apply_reschedule_and_log(ctx, session, now_utc, orig_start_utc, target_utc)
    return {
        "session": serialise_session(
            session, include_coach_fields=ctx.scope.can_view_coach_only_fields
        )
    }
