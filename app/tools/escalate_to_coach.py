"""Handler and description for the escalate_to_coach tool."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.config import format_ist, get_now
from app.db.tables import Escalation, Student
from app.envelope import ErrorCode, ToolError
from app.tools.action_log import ACTION_LOCK, append_action_log
from app.tools.context import ToolContext

ESCALATE_TO_COACH_DESCRIPTION = (
    "Create an escalation task assigned to the student's guidance coach and record it in the action log. "
    "Call this when a teen, parent, or coach requests a mentor change, scheduling help outside self-serve limits, "
    "progress concern, or billing help; "
    "do not call this for general feedback that needs no coach task (use log_feedback). "
    "Arguments: `student_id` (e.g. \"ST009\"), `reason` (`mentor_change`, `schedule`, `progress_concern`, `billing`, or `other`), "
    "and `summary` (1 to 1000 characters, e.g. \"Parent requested weekday evening mentor timings.\"). "
    "Output: returns `task` with `task_id`, `student_id`, `coach_id`, and `reason`. "
    "Errors: `forbidden` (403) if unauthorized; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) for invalid `reason` or `summary` length."
)

_MAX_SUMMARY_LEN = 1000


class EscalationReason(StrEnum):
    MENTOR_CHANGE = "mentor_change"
    SCHEDULE = "schedule"
    PROGRESS_CONCERN = "progress_concern"
    BILLING = "billing"
    OTHER = "other"


class EscalateToCoachArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST009".'
    )
    reason: EscalationReason = Field(
        description="One of mentor_change, schedule, progress_concern, billing, other."
    )
    summary: str = Field(
        description="Concise escalation summary (1 to 1000 characters)."
    )


def _record_escalation(
    ctx: ToolContext,
    student: Student,
    reason: str,
    summary_clean: str,
    now_ist_str: str,
) -> str:
    # Task IDs derive from the SQL table so POST /reset restarts numbering cleanly at T-0001.
    with ACTION_LOCK:
        existing = int(ctx.db.scalar(select(func.count()).select_from(Escalation)) or 0)
        task_id = f"T-{existing + 1:04d}"
        ctx.db.add(
            Escalation(
                task_id=task_id,
                student_id=student.student_id,
                coach_id=student.coach_id,
                caller_id=ctx.scope.caller_id,
                role=ctx.scope.role.value,
                reason=reason,
                summary=summary_clean,
                created_at_ist=now_ist_str,
            )
        )
        ctx.db.commit()
        append_action_log(
            ctx.actions_log_path,
            {
                "timestamp": now_ist_str,
                "tool": "escalate_to_coach",
                "caller_id": ctx.scope.caller_id,
                "role": ctx.scope.role.value,
                "student_id": student.student_id,
                "details": {
                    "task_id": task_id,
                    "coach_id": student.coach_id,
                    "reason": reason,
                    "summary": summary_clean,
                },
            },
        )
    return task_id


def handle_escalate_to_coach(
    ctx: ToolContext, args: EscalateToCoachArgs
) -> dict[str, Any]:
    """Validate summary, persist escalation to SQLite and actions_log.jsonl."""
    summary_clean = args.summary.strip()
    if not summary_clean or len(summary_clean) > _MAX_SUMMARY_LEN:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"summary must be between 1 and {_MAX_SUMMARY_LEN} non-whitespace characters.",
        )

    student = ctx.db.get(Student, ctx.target_student_id)
    assert student is not None  # check_access already verified the target student exists.
    # REQ-5.7.2: coach_id always resolves from students.coach_id rather than caller input.
    task_id = _record_escalation(
        ctx,
        student,
        args.reason.value,
        summary_clean,
        format_ist(get_now(ctx.data_dir)),
    )
    return {
        "task": {
            "task_id": task_id,
            "student_id": student.student_id,
            "coach_id": student.coach_id,
            "reason": args.reason.value,
        }
    }
