"""Handler and description for the get_roadmap tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.tables import Roadmap
from app.tools.context import ToolContext

GET_ROADMAP_DESCRIPTION = (
    "Fetch a student's personal roadmap of goals and milestones. "
    "Call this when asked about goals, milestones, due dates, or what is left on the roadmap; "
    "do not call this for dated coaching logs (use get_progress) or session bookings (use list_sessions). "
    "Arguments: `student_id` (required canonical student ID, e.g. \"ST001\"). "
    "Output: `updated_at` and each milestone's `status` (`done`, `in_progress`, `not_started`) and `due_date` "
    "(YYYY-MM-DD) are returned as recorded in the roadmap sheet; `updated_at` may lag behind recent progress logs, "
    "and milestones with `due_date` before today and status not `done` are overdue. "
    "If no roadmap exists yet for the student, returns `goals: []` with an explanatory `message`. "
    "Errors: `forbidden` (403) if caller cannot access the student; `not_found` (404) if student_id does not exist; "
    "`invalid_request` (400) for malformed arguments."
)


class GetRoadmapArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    student_id: str = Field(
        description='Canonical student ID within caller scope, e.g. "ST001".'
    )


def handle_get_roadmap(ctx: ToolContext, args: GetRoadmapArgs) -> dict[str, Any]:
    """Return a student's recorded roadmap goals and milestones."""
    student_id = ctx.scope.target_student_id or args.student_id
    roadmap = ctx.db.get(Roadmap, student_id)
    if roadmap is None:
        return {
            "student_id": student_id,
            "updated_at": None,
            "goals": [],
            "message": f"No roadmap has been created yet for student {student_id}.",
        }

    return {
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
