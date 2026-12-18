"""Table-driven tests for the single access-control matrix."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session as OrmSession

from app.access import CallerScope, Role, check_access
from app.config import DATA_DIR
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.load import load_all
from app.envelope import ErrorCode, ToolError


@pytest.fixture()
def db_session(tmp_path: Path) -> Iterator[OrmSession]:
    factory = get_session_factory(tmp_path / "access.db")
    load_all(factory, DATA_DIR)
    try:
        with factory() as db:
            yield db
    finally:
        dispose_session_factory(factory)


@pytest.mark.parametrize(
    ("caller_id", "role", "expected_students", "expected_internal"),
    [
        ("ST001", "teen", frozenset({"ST001"}), False),
        (" st005 ", "teen", frozenset({"ST005"}), False),
        ("ST006", "teen", frozenset({"ST006"}), False),
        ("P001", "parent", frozenset({"ST001"}), False),
        ("p004", "parent", frozenset({"ST005", "ST006"}), False),
        ("P006", "parent", frozenset({"ST008"}), False),
        ("P007", "parent", frozenset({"ST008"}), False),
        ("C01", "coach", frozenset({"ST001", "ST002", "ST005", "ST008", "ST012"}), True),
        ("c02", "coach", frozenset({"ST003", "ST006", "ST009", "ST011", "ST014"}), True),
        ("C03", "coach", frozenset({"ST004", "ST007", "ST010", "ST013", "ST015"}), True),
    ],
)
def test_caller_scope_and_internal_visibility(
    db_session: OrmSession,
    caller_id: str,
    role: str,
    expected_students: frozenset[str],
    expected_internal: bool,
) -> None:
    scope = check_access(db_session, caller_id, role)
    assert isinstance(scope, CallerScope)
    assert scope.allowed_student_ids == expected_students
    assert scope.can_view_internal_faqs is expected_internal
    assert scope.can_view_coach_only_fields is expected_internal
    assert scope.role == Role(role)


@pytest.mark.parametrize(
    ("caller_id", "role", "expected_code"),
    [
        ("ST999", "teen", ErrorCode.FORBIDDEN),
        ("P999", "parent", ErrorCode.FORBIDDEN),
        ("C99", "coach", ErrorCode.FORBIDDEN),
        ("P001", "teen", ErrorCode.FORBIDDEN),
        ("C01", "teen", ErrorCode.FORBIDDEN),
        ("S001", "teen", ErrorCode.FORBIDDEN),
        ("ST001", "parent", ErrorCode.FORBIDDEN),
        ("C01", "parent", ErrorCode.FORBIDDEN),
        ("ST001", "coach", ErrorCode.FORBIDDEN),
        ("P001", "coach", ErrorCode.FORBIDDEN),
        ("", "teen", ErrorCode.INVALID_REQUEST),
        ("   ", "parent", ErrorCode.INVALID_REQUEST),
        ("ST001", "admin", ErrorCode.INVALID_REQUEST),
    ],
)
def test_unknown_caller_and_role_mismatch(
    db_session: OrmSession,
    caller_id: str,
    role: str,
    expected_code: ErrorCode,
) -> None:
    with pytest.raises(ToolError) as exc_info:
        check_access(db_session, caller_id, role)
    assert exc_info.value.code == expected_code


@pytest.mark.parametrize(
    ("caller_id", "role", "student_id", "session_id", "expected_code"),
    [
        # Teen: own data allowed, others and sibling forbidden.
        ("ST005", "teen", "ST005", None, None),
        ("ST005", "teen", None, "S002", None),
        ("ST005", "teen", "ST006", None, ErrorCode.FORBIDDEN),
        ("ST005", "teen", None, "S003", ErrorCode.FORBIDDEN),
        ("ST006", "teen", "ST006", None, None),
        ("ST006", "teen", None, "S003", None),
        ("ST006", "teen", "ST005", None, ErrorCode.FORBIDDEN),
        ("ST006", "teen", None, "S002", ErrorCode.FORBIDDEN),
        ("ST001", "teen", "ST002", None, ErrorCode.FORBIDDEN),
        # Parent: P004 sees both siblings ST005 and ST006, not ST001.
        ("P004", "parent", "ST005", None, None),
        ("P004", "parent", "ST006", None, None),
        ("P004", "parent", None, "S002", None),
        ("P004", "parent", None, "S003", None),
        ("P004", "parent", "ST001", None, ErrorCode.FORBIDDEN),
        ("P004", "parent", None, "S001", ErrorCode.FORBIDDEN),
        # Co-parents P006 and P007 share ST008.
        ("P006", "parent", "ST008", None, None),
        ("P007", "parent", "ST008", None, None),
        ("P006", "parent", None, "S012", None),
        ("P007", "parent", "ST007", None, ErrorCode.FORBIDDEN),
        # Coach: assigned students only (C01 has ST005, C02 has ST006).
        ("C01", "coach", "ST005", None, None),
        ("C01", "coach", None, "S002", None),
        ("C01", "coach", "ST006", None, ErrorCode.FORBIDDEN),
        ("C01", "coach", None, "S003", ErrorCode.FORBIDDEN),
        ("C02", "coach", "ST006", None, None),
        ("C02", "coach", None, "S003", None),
        ("C02", "coach", "ST005", None, ErrorCode.FORBIDDEN),
        ("C03", "coach", "ST013", None, None),
        ("C03", "coach", "ST015", None, None),
        ("C03", "coach", None, "S068", None),
        ("C03", "coach", "ST001", None, ErrorCode.FORBIDDEN),
        # Nonexistent targets return not_found for valid callers.
        ("ST001", "teen", "ST999", None, ErrorCode.NOT_FOUND),
        ("P001", "parent", "ST999", None, ErrorCode.NOT_FOUND),
        ("C01", "coach", "ST999", None, ErrorCode.NOT_FOUND),
        ("ST001", "teen", None, "S999", ErrorCode.NOT_FOUND),
        ("P001", "parent", None, "S999", ErrorCode.NOT_FOUND),
        ("C01", "coach", None, "S999", ErrorCode.NOT_FOUND),
        # Blank targets return invalid_request.
        ("ST001", "teen", "  ", None, ErrorCode.INVALID_REQUEST),
        ("ST001", "teen", None, "", ErrorCode.INVALID_REQUEST),
    ],
)
def test_access_matrix(
    db_session: OrmSession,
    caller_id: str,
    role: str,
    student_id: str | None,
    session_id: str | None,
    expected_code: ErrorCode | None,
) -> None:
    if expected_code is None:
        scope = check_access(
            db_session, caller_id, role, student_id=student_id, session_id=session_id
        )
        assert scope.target_student_id is not None
        return

    with pytest.raises(ToolError) as exc_info:
        check_access(
            db_session, caller_id, role, student_id=student_id, session_id=session_id
        )
    assert exc_info.value.code == expected_code
