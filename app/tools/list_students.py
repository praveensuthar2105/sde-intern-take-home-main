"""Handler and description for the list_students tool."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.db.tables import Student
from app.envelope import ErrorCode, ToolError
from app.tools.context import ToolContext

LIST_STUDENTS_DESCRIPTION = (
    "List students the caller is authorized to access. "
    "Call this first when a parent or coach asks about students without giving a student_id, "
    "or to resolve a student's name to a student_id. Do not call this for roadmap, session, or progress details. "
    "Arguments: optional `name` (case-insensitive substring, e.g. \"Aarav\"); omit to return all students in scope. "
    "Returns `students` with `student_id`, `name`, `grade`, `coach_id`, and `status` (`active` or `paused`; "
    "paused students cannot have sessions rescheduled). Phone numbers and emails are never returned. "
    "Returns an empty list if `name` matches no authorized student. "
    "Errors: `forbidden` (403) if caller_id is unknown or mismatches role; `invalid_request` (400) if `name` is blank."
)


class ListStudentsArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(
        default=None,
        description='Optional case-insensitive substring filter on student name, e.g. "Aarav".',
    )


def handle_list_students(ctx: ToolContext, args: ListStudentsArgs) -> dict[str, Any]:
    """Return authorized students, optionally filtered by name substring."""
    name_filter: str | None = None
    if args.name is not None:
        cleaned = " ".join(args.name.strip().lower().split())
        if not cleaned:
            raise ToolError(ErrorCode.INVALID_REQUEST, "name filter must not be empty")
        name_filter = cleaned

    stmt = (
        select(Student)
        .where(Student.student_id.in_(ctx.scope.allowed_student_ids))
        .order_by(Student.student_id.asc())
    )
    students = list(ctx.db.scalars(stmt))
    if name_filter is not None:
        students = [s for s in students if name_filter in s.name.lower()]

    # REQ-5.1 / REQ-7.1: explicit public allow-list; phone and email are never returned.
    return {
        "students": [
            {
                "student_id": s.student_id,
                "name": s.name,
                "grade": s.grade,
                "coach_id": s.coach_id,
                "status": s.status.value,
            }
            for s in students
        ]
    }
