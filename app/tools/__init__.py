"""Tool argument schemas, LLM descriptions, and handler registry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session as OrmSession

from app.access import check_access
from app.tools.context import ToolContext
from app.tools.get_progress import (
    GET_PROGRESS_DESCRIPTION,
    GetProgressArgs,
    handle_get_progress,
)
from app.tools.get_roadmap import (
    GET_ROADMAP_DESCRIPTION,
    GetRoadmapArgs,
    handle_get_roadmap,
)
from app.tools.list_sessions import (
    LIST_SESSIONS_DESCRIPTION,
    ListSessionsArgs,
    handle_list_sessions,
)
from app.tools.list_students import (
    LIST_STUDENTS_DESCRIPTION,
    ListStudentsArgs,
    handle_list_students,
)
from app.tools.search_faqs import (
    SEARCH_FAQS_DESCRIPTION,
    SearchFaqsArgs,
    handle_search_faqs,
)


class EscalationReason(StrEnum):
    MENTOR_CHANGE = "mentor_change"
    SCHEDULE = "schedule"
    PROGRESS_CONCERN = "progress_concern"
    BILLING = "billing"
    OTHER = "other"


class _ArgsBase(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RescheduleSessionArgs(_ArgsBase):
    session_id: str = Field(
        description='Canonical session ID of a scheduled session, e.g. "S005".'
    )
    new_datetime: str = Field(
        description='New start time as ISO-8601 string with explicit offset, e.g. "2026-12-28T17:30:00+05:30".'
    )


class EscalateToCoachArgs(_ArgsBase):
    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST009".'
    )
    reason: EscalationReason = Field(
        description="One of mentor_change, schedule, progress_concern, billing, other."
    )
    summary: str = Field(
        description="Concise escalation summary (1 to 1000 characters)."
    )


class LogFeedbackArgs(_ArgsBase):
    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST010".'
    )
    text: str = Field(
        description="Feedback or complaint text (1 to 2000 characters), stored verbatim."
    )


ToolHandler = Callable[[ToolContext, Any], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    """Public metadata, Pydantic args model, and handler for a tool."""

    name: str
    description: str
    args_model: type[BaseModel]
    handler: ToolHandler
    target_student_arg: str | None = None
    target_session_arg: str | None = None


_RESCHEDULE_DESCRIPTION = (
    "Move an upcoming scheduled session to a new date and time and record the action. "
    "Call this only when the caller asks to reschedule a specific scheduled session; "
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

_ESCALATE_DESCRIPTION = (
    "Create an escalation task assigned to the student's guidance coach and record it in the action log. "
    "Call this when a family requests a mentor change, scheduling help outside self-serve limits, progress concern, or billing help; "
    "do not call this for general feedback that needs no coach task (use log_feedback). "
    "Arguments: `student_id` (e.g. \"ST009\"), `reason` (`mentor_change`, `schedule`, `progress_concern`, `billing`, or `other`), "
    "and `summary` (1 to 1000 characters, e.g. \"Parent requested weekday evening mentor timings.\"). "
    "Output: returns `task` with `task_id`, `student_id`, `coach_id`, and `reason`. "
    "Errors: `forbidden` (403) if unauthorized; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) for invalid `reason` or `summary` length."
)

_LOG_FEEDBACK_DESCRIPTION = (
    "Record feedback or a complaint about a student's experience verbatim in the action log. "
    "Call this when a teen, parent, or coach shares feedback or a complaint that should be logged; "
    "do not call this when a coach action task is needed (use escalate_to_coach). "
    "Arguments: `student_id` (e.g. \"ST010\") and `text` (1 to 2000 characters, stored verbatim). "
    "Output: returns `feedback` with `feedback_id` and `student_id`. "
    "Errors: `forbidden` (403) if unauthorized; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) if `text` is empty or exceeds 2000 characters."
)


def _handle_reschedule_session(
    _ctx: ToolContext, _args: RescheduleSessionArgs
) -> dict[str, Any]:
    raise NotImplementedError("reschedule_session is not implemented yet")


def _handle_escalate_to_coach(
    _ctx: ToolContext, _args: EscalateToCoachArgs
) -> dict[str, Any]:
    raise NotImplementedError("escalate_to_coach is not implemented yet")


def _handle_log_feedback(
    _ctx: ToolContext, _args: LogFeedbackArgs
) -> dict[str, Any]:
    raise NotImplementedError("log_feedback is not implemented yet")


TOOLS: dict[str, ToolSpec] = {
    "list_students": ToolSpec(
        name="list_students",
        description=LIST_STUDENTS_DESCRIPTION,
        args_model=ListStudentsArgs,
        handler=handle_list_students,
    ),
    "get_roadmap": ToolSpec(
        name="get_roadmap",
        description=GET_ROADMAP_DESCRIPTION,
        args_model=GetRoadmapArgs,
        handler=handle_get_roadmap,
        target_student_arg="student_id",
    ),
    "list_sessions": ToolSpec(
        name="list_sessions",
        description=LIST_SESSIONS_DESCRIPTION,
        args_model=ListSessionsArgs,
        handler=handle_list_sessions,
        target_student_arg="student_id",
    ),
    "get_progress": ToolSpec(
        name="get_progress",
        description=GET_PROGRESS_DESCRIPTION,
        args_model=GetProgressArgs,
        handler=handle_get_progress,
        target_student_arg="student_id",
    ),
    "search_faqs": ToolSpec(
        name="search_faqs",
        description=SEARCH_FAQS_DESCRIPTION,
        args_model=SearchFaqsArgs,
        handler=handle_search_faqs,
    ),
    "reschedule_session": ToolSpec(
        name="reschedule_session",
        description=_RESCHEDULE_DESCRIPTION,
        args_model=RescheduleSessionArgs,
        handler=_handle_reschedule_session,
        target_session_arg="session_id",
    ),
    "escalate_to_coach": ToolSpec(
        name="escalate_to_coach",
        description=_ESCALATE_DESCRIPTION,
        args_model=EscalateToCoachArgs,
        handler=_handle_escalate_to_coach,
        target_student_arg="student_id",
    ),
    "log_feedback": ToolSpec(
        name="log_feedback",
        description=_LOG_FEEDBACK_DESCRIPTION,
        args_model=LogFeedbackArgs,
        handler=_handle_log_feedback,
        target_student_arg="student_id",
    ),
}


def execute_tool(
    spec: ToolSpec,
    *,
    db: OrmSession,
    caller_id: str,
    role: str,
    raw_args: dict[str, Any],
    data_dir: Path,
    actions_log_path: Path,
) -> dict[str, Any]:
    """Enforce caller and target access first, then validate args and invoke handler."""
    raw_student = (
        raw_args.get(spec.target_student_arg)
        if spec.target_student_arg is not None
        else None
    )
    raw_session = (
        raw_args.get(spec.target_session_arg)
        if spec.target_session_arg is not None
        else None
    )
    scope = check_access(
        db,
        caller_id,
        role,
        student_id=raw_student if isinstance(raw_student, str) else None,
        session_id=raw_session if isinstance(raw_session, str) else None,
    )
    parsed_args = spec.args_model.model_validate(raw_args)
    ctx = ToolContext(
        db=db,
        scope=scope,
        data_dir=data_dir,
        actions_log_path=actions_log_path,
    )
    return spec.handler(ctx, parsed_args)
