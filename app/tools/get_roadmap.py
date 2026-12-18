"""Handler and description for the get_roadmap tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db.checks import MilestoneConflict, find_milestone_conflicts
from app.db.tables import MilestoneStatus, ProgressLog, Roadmap
from app.tools.context import ToolContext

GET_ROADMAP_DESCRIPTION = (
    "Fetch a student's personal roadmap of goals and milestones. "
    "Call this when asked about goals, milestones, due dates, or what is left on the roadmap; "
    "do not call this for dated coaching logs (use get_progress) or session bookings (use list_sessions). "
    "Arguments: `student_id` (required canonical student ID, e.g. \"ST001\"). "
    "Output: `updated_at` and each milestone's `status` (`done`, `in_progress`, `not_started`) and `due_date` "
    "(YYYY-MM-DD) are returned as recorded in the roadmap sheet; `updated_at` may lag behind recent progress logs, "
    "and milestones with `due_date` before today and status not `done` are overdue. "
    "If any progress log contradicts a milestone marked `done`, a `conflicts` list is included to flag it. "
    "If no roadmap exists yet for the student, returns `goals: []` with an explanatory `message`. "
    "Errors: `forbidden` (403) if caller cannot access the student; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) for malformed arguments."
)


class GetRoadmapArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST001".'
    )


def _find_roadmap_conflicts(
    ctx: ToolContext, roadmap: Roadmap
) -> list[MilestoneConflict]:
    done_milestones = [
        (ms.milestone_id, ms.title)
        for goal in roadmap.goals
        for ms in goal.milestones
        if ms.status == MilestoneStatus.DONE
    ]
    logs_stmt = (
        select(ProgressLog)
        .where(ProgressLog.student_id == roadmap.student_id)
        .order_by(ProgressLog.date.asc(), ProgressLog.log_id.asc())
    )
    logs = [
        (log.log_id, log.date.isoformat(), log.text)
        for log in ctx.db.scalars(logs_stmt)
    ]
    return find_milestone_conflicts(done_milestones, logs)


def _serialise_roadmap(
    roadmap: Roadmap, conflicts: list[MilestoneConflict]
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "student_id": roadmap.student_id,
        "updated_at": roadmap.updated_at.isoformat(),
        "goals": [
            {
                "goal_id": goal.goal_id,
                "title": goal.title,
                "milestones": [
                    {
                        "milestone_id": ms.milestone_id,
                        "title": ms.title,
                        "status": ms.status.value,
                        "due_date": ms.due_date.isoformat(),
                    }
                    for ms in goal.milestones
                ],
            }
            for goal in roadmap.goals
        ],
    }
    # REQ-5.2.5 / REQ-8.2: surface L057 vs ST002-G1-M2 conflicts only when present to match clean sample_calls.
    if conflicts:
        payload["conflicts"] = [
            {
                "milestone_id": item.milestone_id,
                "log_id": item.log_id,
                "date": item.log_date,
                "detail": item.detail,
            }
            for item in conflicts
        ]
    return payload


def handle_get_roadmap(ctx: ToolContext, _args: GetRoadmapArgs) -> dict[str, Any]:
    """Return recorded roadmap goals and milestones, flagging log contradictions."""
    student_id = ctx.target_student_id
    roadmap = ctx.db.get(Roadmap, student_id)
    if roadmap is None:
        # REQ-5.2.4: ST015 has no roadmap yet; return empty goals with an explicit message instead of guessing.
        return {
            "student_id": student_id,
            "updated_at": None,
            "goals": [],
            "message": f"No roadmap has been created yet for student {student_id}.",
        }
    conflicts = _find_roadmap_conflicts(ctx, roadmap)
    return _serialise_roadmap(roadmap, conflicts)
