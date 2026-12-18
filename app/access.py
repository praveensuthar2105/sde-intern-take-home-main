"""Single access-control module enforcing caller identity, scope, and visibility."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.orm import Session as OrmSession

from app.db.normalise import normalise_id
from app.db.tables import Coach, Parent, Session, Student
from app.envelope import ErrorCode, ToolError


class Role(StrEnum):
    """Supported caller roles."""

    TEEN = "teen"
    PARENT = "parent"
    COACH = "coach"


_ROLE_PREFIX: dict[Role, str] = {
    Role.TEEN: "ST",
    Role.PARENT: "P",
    Role.COACH: "C",
}


@dataclass(frozen=True)
class CallerScope:
    """Resolved caller permissions and target IDs."""

    caller_id: str
    role: Role
    allowed_student_ids: frozenset[str]
    can_view_internal_faqs: bool
    # Coaches see internal_note, mentor_id, and logged_by; families never do (REQ-7.2).
    can_view_coach_only_fields: bool
    target_student_id: str | None = None
    target_session_id: str | None = None


def _parse_role(role: str) -> Role:
    try:
        return Role(role.strip().lower())
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST, f"Invalid role: {role!r}"
        ) from exc


def _normalise_required_id(raw_id: str, label: str) -> str:
    try:
        return normalise_id(raw_id)
    except ValueError as exc:
        raise ToolError(
            ErrorCode.INVALID_REQUEST, f"{label} must not be empty"
        ) from exc


def _load_allowed_students(
    db: OrmSession, caller_id: str, role: Role
) -> frozenset[str]:
    if not caller_id.startswith(_ROLE_PREFIX[role]):
        raise ToolError(
            ErrorCode.FORBIDDEN,
            f"Caller {caller_id} does not match role {role.value!r}",
        )
    if role == Role.TEEN:
        student = db.get(Student, caller_id)
        if student is None:
            raise ToolError(ErrorCode.FORBIDDEN, f"Unknown caller {caller_id}")
        return frozenset({student.student_id})
    if role == Role.PARENT:
        parent = db.get(Parent, caller_id)
        if parent is None:
            raise ToolError(ErrorCode.FORBIDDEN, f"Unknown caller {caller_id}")
        return frozenset(s.student_id for s in parent.students)
    coach = db.get(Coach, caller_id)
    if coach is None:
        raise ToolError(ErrorCode.FORBIDDEN, f"Unknown caller {caller_id}")
    return frozenset(s.student_id for s in coach.students)


def _authorize_student(
    db: OrmSession, allowed: frozenset[str], raw_student_id: str
) -> str:
    # Known callers get 404 for nonexistent IDs before 403 for out-of-scope IDs (no PII leaked).
    student_id = _normalise_required_id(raw_student_id, "student_id")
    student = db.get(Student, student_id)
    if student is None:
        raise ToolError(ErrorCode.NOT_FOUND, f"Student {student_id} not found")
    if student_id not in allowed:
        raise ToolError(
            ErrorCode.FORBIDDEN, f"Not authorized to access student {student_id}"
        )
    return student_id


def _authorize_session(
    db: OrmSession, allowed: frozenset[str], raw_session_id: str
) -> tuple[str, str]:
    # Known callers get 404 for nonexistent IDs before 403 for out-of-scope IDs (no PII leaked).
    session_id = _normalise_required_id(raw_session_id, "session_id")
    session = db.get(Session, session_id)
    if session is None:
        raise ToolError(ErrorCode.NOT_FOUND, f"Session {session_id} not found")
    if session.student_id not in allowed:
        raise ToolError(
            ErrorCode.FORBIDDEN, f"Not authorized to access session {session_id}"
        )
    return session_id, session.student_id


def check_access(
    db: OrmSession,
    caller_id: str,
    role: str,
    *,
    student_id: str | None = None,
    session_id: str | None = None,
) -> CallerScope:
    """Validate caller identity, resolve allowed student scope, and check target IDs."""
    parsed_role = _parse_role(role)
    norm_caller_id = _normalise_required_id(caller_id, "caller_id")
    # Validate caller (403) before resolving targets (404/403) so unknown callers cannot probe IDs.
    allowed = _load_allowed_students(db, norm_caller_id, parsed_role)

    target_student: str | None = None
    target_session: str | None = None
    if student_id is not None:
        target_student = _authorize_student(db, allowed, student_id)
    if session_id is not None:
        target_session, session_student_id = _authorize_session(db, allowed, session_id)
        if target_student is not None and target_student != session_student_id:
            raise ToolError(
                ErrorCode.FORBIDDEN,
                f"Session {target_session} does not belong to student {target_student}",
            )
        target_student = session_student_id

    is_coach = parsed_role == Role.COACH
    return CallerScope(
        caller_id=norm_caller_id,
        role=parsed_role,
        allowed_student_ids=allowed,
        can_view_internal_faqs=is_coach,
        can_view_coach_only_fields=is_coach,
        target_student_id=target_student,
        target_session_id=target_session,
    )
