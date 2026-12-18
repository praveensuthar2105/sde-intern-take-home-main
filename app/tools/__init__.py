"""Tool argument schemas, LLM descriptions, and handler registry."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session as OrmSession

from app.access import check_access
from app.tools.context import ToolContext
from app.tools.escalate_to_coach import (
    ESCALATE_TO_COACH_DESCRIPTION,
    EscalateToCoachArgs,
    handle_escalate_to_coach,
)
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
from app.tools.log_feedback import (
    LOG_FEEDBACK_DESCRIPTION,
    LogFeedbackArgs,
    handle_log_feedback,
)
from app.tools.reschedule_session import (
    RESCHEDULE_SESSION_DESCRIPTION,
    RescheduleSessionArgs,
    handle_reschedule_session,
)
from app.tools.search_faqs import (
    SEARCH_FAQS_DESCRIPTION,
    SearchFaqsArgs,
    handle_search_faqs,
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
        description=RESCHEDULE_SESSION_DESCRIPTION,
        args_model=RescheduleSessionArgs,
        handler=handle_reschedule_session,
        target_session_arg="session_id",
    ),
    "escalate_to_coach": ToolSpec(
        name="escalate_to_coach",
        description=ESCALATE_TO_COACH_DESCRIPTION,
        args_model=EscalateToCoachArgs,
        handler=handle_escalate_to_coach,
        target_student_arg="student_id",
    ),
    "log_feedback": ToolSpec(
        name="log_feedback",
        description=LOG_FEEDBACK_DESCRIPTION,
        args_model=LogFeedbackArgs,
        handler=handle_log_feedback,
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
    # REQ-2.7 / REQ-7.7: check caller scope before validating args so out-of-scope callers get 403, not 400.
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
