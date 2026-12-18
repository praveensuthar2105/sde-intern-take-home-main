"""Handler and description for the log_feedback tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.config import format_ist, get_now
from app.db.tables import Feedback
from app.envelope import ErrorCode, ToolError
from app.tools.action_log import ACTION_LOCK, append_action_log
from app.tools.context import ToolContext

LOG_FEEDBACK_DESCRIPTION = (
    "Record feedback or a complaint about a student's experience verbatim in the action log. "
    "Call this when a teen, parent, or coach shares feedback or a complaint that should be logged; "
    "do not call this when a coach action task is needed (use escalate_to_coach). "
    "Arguments: `student_id` (e.g. \"ST010\") and `text` (1 to 2000 characters, stored verbatim). "
    "Output: returns `feedback` with `feedback_id` and `student_id`. "
    "Errors: `forbidden` (403) if unauthorized; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) if `text` is empty or exceeds 2000 characters."
)

_MAX_FEEDBACK_LEN = 2000


class LogFeedbackArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST010".'
    )
    text: str = Field(
        description="Feedback or complaint text (1 to 2000 characters), stored verbatim."
    )


def _record_feedback(
    ctx: ToolContext, student_id: str, text: str, now_ist_str: str
) -> str:
    # Feedback IDs derive from SQL so deleting actions_log.jsonl never causes collisions before /reset.
    with ACTION_LOCK:
        existing = int(ctx.db.scalar(select(func.count()).select_from(Feedback)) or 0)
        feedback_id = f"FB-{existing + 1:04d}"
        ctx.db.add(
            Feedback(
                feedback_id=feedback_id,
                student_id=student_id,
                caller_id=ctx.scope.caller_id,
                role=ctx.scope.role.value,
                text=text,
                created_at_ist=now_ist_str,
            )
        )
        ctx.db.commit()
        append_action_log(
            ctx.actions_log_path,
            {
                "timestamp": now_ist_str,
                "tool": "log_feedback",
                "caller_id": ctx.scope.caller_id,
                "role": ctx.scope.role.value,
                "student_id": student_id,
                "details": {
                    "feedback_id": feedback_id,
                    "text": text,
                },
            },
        )
    return feedback_id


def handle_log_feedback(ctx: ToolContext, args: LogFeedbackArgs) -> dict[str, Any]:
    """Validate feedback length and persist verbatim text to SQLite and actions_log.jsonl."""
    # REQ-5.8.2: reject empty/oversized trimmed lengths, while storing args.text verbatim.
    stripped_len = len(args.text.strip())
    if stripped_len == 0 or stripped_len > _MAX_FEEDBACK_LEN:
        raise ToolError(
            ErrorCode.INVALID_REQUEST,
            f"text must be non-empty and at most {_MAX_FEEDBACK_LEN} characters after stripping whitespace.",
        )

    student_id = ctx.target_student_id
    feedback_id = _record_feedback(
        ctx, student_id, args.text, format_ist(get_now(ctx.data_dir))
    )
    return {
        "feedback": {
            "feedback_id": feedback_id,
            "student_id": student_id,
        }
    }
