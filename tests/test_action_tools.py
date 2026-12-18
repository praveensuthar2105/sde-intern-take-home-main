"""End-to-end tests for the three action tools and actions_log.jsonl."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import DATA_DIR, UTC, get_now
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.tables import Escalation, Feedback, Session, SessionStatus
from app.main import create_app
from app.tools.action_log import append_action_log, read_action_log


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[tuple[TestClient, Path, Path]]:
    db_path = tmp_path / "actions.db"
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(db_path=db_path, data_dir=DATA_DIR, actions_log_path=log_path)
    with TestClient(app) as client:
        yield client, db_path, log_path


def test_reschedule_updates_session_reflects_in_list_sessions_and_logs(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env
    resp = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {
                "session_id": "S005",
                "new_datetime": "2026-12-28T17:30:00+05:30",
            },
        },
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["session"]["start"] == "2026-12-28T17:30:00+05:30"

    # Subsequent list_sessions reflects the rescheduled time.
    listed = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"student_id": "ST014", "status": "upcoming"},
        },
    )
    by_id = {s["session_id"]: s for s in listed.json()["data"]["sessions"]}
    assert by_id["S005"]["start"] == "2026-12-28T17:30:00+05:30"

    entries = read_action_log(log_path)
    assert len(entries) == 1
    assert entries[0]["tool"] == "reschedule_session"
    assert entries[0]["student_id"] == "ST014"
    assert entries[0]["details"]["session_id"] == "S005"


def test_reschedule_notice_rule_refuses_under_12h_and_s007(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, db_path, log_path = env
    # S007 is 1.5h after now (2026-12-21T11:30+05:30 vs 10:00+05:30).
    s007 = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST007",
            "role": "teen",
            "args": {
                "session_id": "S007",
                "new_datetime": "2026-12-28T18:00:00+05:30",
            },
        },
    )
    assert s007.status_code == 400
    assert s007.json()["error"]["code"] == "invalid_request"

    # Test exact 12-hour boundary (now is 2026-12-21T04:30:00Z): 11h59m fails, 12h00m succeeds.
    factory = get_session_factory(db_path)
    try:
        with factory() as db, db.begin():
            db.add(
                Session(
                    session_id="S901",
                    student_id="ST001",
                    mentor_id="M01",
                    mentor_name="Karan Oberoi",
                    type="mentor_1on1",
                    start=datetime(2026, 12, 21, 16, 29),
                    duration_min=45,
                    status=SessionStatus.SCHEDULED,
                )
            )
            db.add(
                Session(
                    session_id="S902",
                    student_id="ST001",
                    mentor_id="M01",
                    mentor_name="Karan Oberoi",
                    type="mentor_1on1",
                    start=datetime(2026, 12, 21, 16, 30),
                    duration_min=45,
                    status=SessionStatus.SCHEDULED,
                )
            )
    finally:
        dispose_session_factory(factory)

    under = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"session_id": "S901", "new_datetime": "2026-12-28T18:00:00+05:30"},
        },
    )
    assert under.status_code == 400
    assert under.json()["error"]["code"] == "invalid_request"

    exact = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"session_id": "S902", "new_datetime": "2026-12-28T18:00:00+05:30"},
        },
    )
    assert exact.status_code == 200
    assert len(read_action_log(log_path)) == 1


def test_reschedule_monthly_cap_of_three_and_winter_break_rules(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env
    # Winter break: 30 Dec to 3 Jan inclusive refused; 29 Dec & 4 Jan allowed; S068 moved off 3 Jan allowed.
    for bad_date in (
        "2026-12-30T17:00:00+05:30",
        "2026-12-31T17:00:00+05:30",
        "2027-01-01T17:00:00+05:30",
        "2027-01-03T17:00:00+05:30",
    ):
        resp = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": bad_date},
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "invalid_request"

    # Moving S068 off 3 Jan onto 4 Jan is allowed.
    s068_move = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST015",
            "role": "teen",
            "args": {"session_id": "S068", "new_datetime": "2027-01-04T17:00:00+05:30"},
        },
    )
    assert s068_move.status_code == 200

    # Monthly cap of 3 for ST014 in December 2026 (counted by action timestamp IST).
    for idx, dt in enumerate(
        (
            "2026-12-28T17:00:00+05:30",
            "2026-12-29T17:00:00+05:30",
            "2027-01-05T17:00:00+05:30",
        ),
        start=1,
    ):
        ok = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": dt},
            },
        )
        assert ok.status_code == 200, f"Move {idx} failed: {ok.json()}"

    fourth = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2027-01-06T17:00:00+05:30"},
        },
    )
    assert fourth.status_code == 400
    assert fourth.json()["error"]["code"] == "invalid_request"
    # Only the 4 successful actions (1 for S068 + 3 for S005) are logged.
    assert len(read_action_log(log_path)) == 4


def test_reschedule_paused_student_offset_and_status_refusals(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, db_path, log_path = env

    # Missing offset returns 422 needs_clarification.
    no_offset = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"},
        },
    )
    assert no_offset.status_code == 422
    assert no_offset.json()["error"]["code"] == "needs_clarification"

    # Past new_datetime refused with 400.
    past_target = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-20T17:30:00+05:30"},
        },
    )
    assert past_target.status_code == 400
    assert past_target.json()["error"]["code"] == "invalid_request"

    # Completed (S010), cancelled (S009), and past-scheduled (S006) sessions refused.
    for caller, role, sid in (
        ("ST003", "teen", "S010"),
        ("ST004", "teen", "S009"),
        ("P002", "parent", "S006"),
    ):
        resp = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": caller,
                "role": role,
                "args": {"session_id": sid, "new_datetime": "2026-12-28T17:30:00+05:30"},
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "invalid_request"

    # Paused student ST013 refused even for a future scheduled session.
    factory = get_session_factory(db_path)
    try:
        with factory() as db, db.begin():
            db.add(
                Session(
                    session_id="S903",
                    student_id="ST013",
                    mentor_id="M01",
                    mentor_name="Karan Oberoi",
                    type="mentor_1on1",
                    start=datetime(2026, 12, 27, 12, 0),
                    duration_min=45,
                    status=SessionStatus.SCHEDULED,
                )
            )
    finally:
        dispose_session_factory(factory)

    paused_resp = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P013",
            "role": "parent",
            "args": {"session_id": "S903", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    )
    assert paused_resp.status_code == 400
    assert paused_resp.json()["error"]["code"] == "invalid_request"

    # Zero refusals written to actions_log.jsonl.
    assert read_action_log(log_path) == []

    # Coach response includes internal_note/mentor_id; family does not.
    coach_ok = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "C02",
            "role": "coach",
            "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    )
    assert coach_ok.status_code == 200
    assert "mentor_id" in coach_ok.json()["data"]["session"]
    assert len(read_action_log(log_path)) == 1
    assert datetime.fromisoformat(read_action_log(log_path)[0]["timestamp"]).utcoffset() == UTC.utcoffset(None) or "+05:30" in read_action_log(log_path)[0]["timestamp"]


def test_escalate_to_coach_reasons_length_paused_allowed_and_logging(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env

    # All 5 allowed reasons work, including paused student ST013 -> C03.
    reasons = ("mentor_change", "schedule", "progress_concern", "billing", "other")
    for idx, reason in enumerate(reasons, start=1):
        resp = client.post(
            "/tools/escalate_to_coach",
            json={
                "caller_id": "P013",
                "role": "parent",
                "args": {
                    "student_id": "ST013",
                    "reason": reason,
                    "summary": f"Request {idx}",
                },
            },
        )
        assert resp.status_code == 200
        assert resp.json()["data"]["task"] == {
            "task_id": f"T-{idx:04d}",
            "student_id": "ST013",
            "coach_id": "C03",
            "reason": reason,
        }

    # Invalid reason and invalid summary lengths (empty, 1001 chars) return 400 and do not log.
    before = len(read_action_log(log_path))
    for bad_args in (
        {"student_id": "ST013", "reason": "unknown_reason", "summary": "Valid"},
        {"student_id": "ST013", "reason": "other", "summary": "   "},
        {"student_id": "ST013", "reason": "other", "summary": "x" * 1001},
    ):
        bad = client.post(
            "/tools/escalate_to_coach",
            json={"caller_id": "P013", "role": "parent", "args": bad_args},
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "invalid_request"
    assert len(read_action_log(log_path)) == before

    # Exact 1000-character summary succeeds.
    max_ok = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P004",
            "role": "parent",
            "args": {"student_id": "ST005", "reason": "schedule", "summary": "a" * 1000},
        },
    )
    assert max_ok.status_code == 200
    assert max_ok.json()["data"]["task"]["coach_id"] == "C01"


def test_log_feedback_verbatim_length_bounds_and_reset_clears_log(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env

    verbatim_text = "  Session felt rushed.\nNeeds more Q&A time.  "
    ok = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST013",
            "role": "teen",
            "args": {"student_id": "ST013", "text": verbatim_text},
        },
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["feedback"] == {
        "feedback_id": "FB-0001",
        "student_id": "ST013",
    }

    # Exact 2000 chars after stripping surrounding whitespace allowed and stored verbatim.
    padded_2000 = "  " + ("b" * 2000) + "  "
    ok_2000 = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": {"student_id": "ST010", "text": padded_2000},
        },
    )
    assert ok_2000.status_code == 200
    assert ok_2000.json()["data"]["feedback"]["feedback_id"] == "FB-0002"

    # Empty/whitespace and >2000 chars after stripping refused without logging.
    for bad_text in ("", "   ", "b" * 2001):
        bad = client.post(
            "/tools/log_feedback",
            json={
                "caller_id": "ST010",
                "role": "teen",
                "args": {"student_id": "ST010", "text": bad_text},
            },
        )
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "invalid_request"

    lines = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["details"]["text"] == verbatim_text
    assert lines[1]["details"]["text"] == padded_2000

    # IDs come from SQL tables so editing/clearing the log file does not cause ID collisions.
    log_path.unlink()
    ok_third = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": {"student_id": "ST010", "text": "Third feedback"},
        },
    )
    assert ok_third.json()["data"]["feedback"]["feedback_id"] == "FB-0003"

    # POST /reset clears log AND Feedback/Escalation tables so next feedback starts at FB-0001 again.
    reset = client.post("/reset")
    assert reset.status_code == 200
    assert not log_path.exists()
    factory = get_session_factory(env[1])
    try:
        with factory() as db:
            assert db.query(Feedback).count() == 0
            assert db.query(Escalation).count() == 0
    finally:
        dispose_session_factory(factory)
    after_reset = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "ST010",
            "role": "teen",
            "args": {"student_id": "ST010", "text": "Fresh feedback"},
        },
    )
    assert after_reset.json()["data"]["feedback"]["feedback_id"] == "FB-0001"


def test_reschedule_winter_break_exact_ist_and_utc_boundaries(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env

    # 2026-12-29T18:30:00Z is 2026-12-30T00:00:00+05:30 (first instant of winter break -> 400).
    # 2027-01-03T23:59:59+05:30 is the last second of winter break -> 400.
    for blocked in ("2026-12-29T18:30:00Z", "2027-01-03T23:59:59+05:30"):
        resp = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": blocked},
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "invalid_request"
    assert read_action_log(log_path) == []

    # 2026-12-29T23:59:59+05:30 (day before break) and 2027-01-03T18:30:00Z (= 2027-01-04T00:00:00+05:30) succeed.
    dec29 = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2026-12-29T23:59:59+05:30"},
        },
    )
    assert dec29.status_code == 200
    assert dec29.json()["data"]["session"]["start"] == "2026-12-29T23:59:59+05:30"

    jan04 = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2027-01-03T18:30:00Z"},
        },
    )
    assert jan04.status_code == 200
    assert jan04.json()["data"]["session"]["start"] == "2027-01-04T00:00:00+05:30"


def test_reschedule_monthly_cap_ignores_prior_months_other_students_and_other_tools(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env

    # Seed prior-month (2026-11) reschedules and another student's reschedules directly into log.
    for ts, sid in (
        ("2026-11-10T10:00:00+05:30", "ST014"),
        ("2026-11-15T10:00:00+05:30", "ST014"),
        ("2026-11-20T10:00:00+05:30", "ST014"),
        ("2026-12-10T10:00:00+05:30", "ST015"),
        ("2026-12-11T10:00:00+05:30", "ST015"),
        ("2026-12-12T10:00:00+05:30", "ST015"),
    ):
        append_action_log(
            log_path,
            {
                "timestamp": ts,
                "tool": "reschedule_session",
                "caller_id": "P014",
                "role": "parent",
                "student_id": sid,
                "details": {"session_id": "S005", "old_start": ts, "new_start": ts},
            },
        )

    # Non-reschedule actions for ST014 in December 2026 do not consume the reschedule cap.
    assert (
        client.post(
            "/tools/escalate_to_coach",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"student_id": "ST014", "reason": "schedule", "summary": "Test"},
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/tools/log_feedback",
            json={
                "caller_id": "ST014",
                "role": "teen",
                "args": {"student_id": "ST014", "text": "Good session"},
            },
        ).status_code
        == 200
    )

    # ST014 still gets all 3 December reschedules, while malformed and at-now datetimes fail with 400.
    bad_syntax = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "not-a-date"},
        },
    )
    assert bad_syntax.status_code == 400
    assert bad_syntax.json()["error"]["code"] == "invalid_request"

    at_now = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": get_now(DATA_DIR).isoformat()},
        },
    )
    assert at_now.status_code == 400
    assert at_now.json()["error"]["code"] == "invalid_request"

    for dt in (
        "2026-12-28T17:00:00+05:30",
        "2026-12-29T17:00:00+05:30",
        "2027-01-05T17:00:00+05:30",
    ):
        resp = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": dt},
            },
        )
        assert resp.status_code == 200

    fourth = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "P014",
            "role": "parent",
            "args": {"session_id": "S005", "new_datetime": "2027-01-06T17:00:00+05:30"},
        },
    )
    assert fourth.status_code == 400
    assert fourth.json()["error"]["code"] == "invalid_request"


def test_escalate_to_coach_summary_bounds_teen_caller_and_extra_args(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env

    # Empty string summary (len 0) refused; extra coach_id field rejected (400).
    empty_sum = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {"student_id": "ST009", "reason": "mentor_change", "summary": ""},
        },
    )
    assert empty_sum.status_code == 400
    assert empty_sum.json()["error"]["code"] == "invalid_request"

    extra_coach = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {
                "student_id": "ST009",
                "reason": "mentor_change",
                "summary": "Valid",
                "coach_id": "C01",
            },
        },
    )
    assert extra_coach.status_code == 400
    assert extra_coach.json()["error"]["code"] == "invalid_request"
    assert read_action_log(log_path) == []

    # 1-char minimum and 1000-char padded summary succeed; in-scope teen caller allowed.
    min_sum = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "ST009",
            "role": "teen",
            "args": {"student_id": "ST009", "reason": "other", "summary": "x"},
        },
    )
    assert min_sum.status_code == 200
    assert min_sum.json()["data"]["task"]["coach_id"] == "C02"

    padded_max = client.post(
        "/tools/escalate_to_coach",
        json={
            "caller_id": "P009",
            "role": "parent",
            "args": {
                "student_id": "ST009",
                "reason": "billing",
                "summary": " " + ("z" * 1000) + " ",
            },
        },
    )
    assert padded_max.status_code == 200
    assert len(read_action_log(log_path)) == 2


def test_log_feedback_min_bound_script_verbatim_and_parent_caller(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, db_path, log_path = env

    min_ok = client.post(
        "/tools/log_feedback",
        json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "x"}},
    )
    assert min_ok.status_code == 200

    script_text = "<script>alert(1)</script>"
    script_ok = client.post(
        "/tools/log_feedback",
        json={
            "caller_id": "P010",
            "role": "parent",
            "args": {"student_id": "ST010", "text": script_text},
        },
    )
    assert script_ok.status_code == 200
    fb_id = script_ok.json()["data"]["feedback"]["feedback_id"]

    factory = get_session_factory(db_path)
    try:
        with factory() as db:
            row = db.get(Feedback, fb_id)
            assert row is not None and row.text == script_text
    finally:
        dispose_session_factory(factory)

    entries = read_action_log(log_path)
    assert len(entries) == 2
    assert entries[1]["details"]["text"] == script_text


def test_action_log_exact_schema_and_meta_now_timestamps(
    env: tuple[TestClient, Path, Path],
) -> None:
    client, _, log_path = env
    expected_ts = get_now(DATA_DIR).isoformat(timespec="seconds")

    assert (
        client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/tools/escalate_to_coach",
            json={
                "caller_id": "P009",
                "role": "parent",
                "args": {"student_id": "ST009", "reason": "schedule", "summary": "Evening slot."},
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/tools/log_feedback",
            json={
                "caller_id": "ST010",
                "role": "teen",
                "args": {"student_id": "ST010", "text": "Great session."},
            },
        ).status_code
        == 200
    )

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]
    expected_keys = {"timestamp", "tool", "caller_id", "role", "student_id", "details"}
    for entry in parsed:
        assert set(entry.keys()) == expected_keys
        assert entry["timestamp"] == expected_ts

    assert parsed[0]["tool"] == "reschedule_session"
    assert set(parsed[0]["details"].keys()) == {"session_id", "old_start", "new_start"}
    assert parsed[1]["tool"] == "escalate_to_coach"
    assert set(parsed[1]["details"].keys()) == {"task_id", "coach_id", "reason", "summary"}
    assert parsed[2]["tool"] == "log_feedback"
    assert set(parsed[2]["details"].keys()) == {"feedback_id", "text"}


def test_reschedule_cap_shared_across_roles_and_month_boundaries(
    tmp_path: Path,
) -> None:
    # Shared cap: parent + coach + teen reschedules for ST014 sum to 3; 4th by coach fails.
    db_path = tmp_path / "shared_cap.db"
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(db_path=db_path, data_dir=DATA_DIR, actions_log_path=log_path)
    with TestClient(app) as client:
        for caller_id, role, dt in (
            ("P014", "parent", "2026-12-28T17:00:00+05:30"),
            ("C02", "coach", "2026-12-29T17:00:00+05:30"),
            ("ST014", "teen", "2027-01-05T17:00:00+05:30"),
        ):
            ok = client.post(
                "/tools/reschedule_session",
                json={"caller_id": caller_id, "role": role, "args": {"session_id": "S005", "new_datetime": dt}},
            )
            assert ok.status_code == 200

        blocked = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "C02",
                "role": "coach",
                "args": {"session_id": "S005", "new_datetime": "2027-01-06T17:00:00+05:30"},
            },
        )
        assert blocked.status_code == 400
        assert blocked.json()["error"]["code"] == "invalid_request"

    # Reverse month boundary: in Jan 2027, 3 prior Dec 2026 moves do NOT block a Jan move.
    jan_data = tmp_path / "jan_data"
    shutil.copytree(DATA_DIR, jan_data)
    meta_path = jan_data / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["now"] = "2027-01-04T10:00:00+05:30"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    jan_log = tmp_path / "jan_actions_log.jsonl"
    jan_app = create_app(db_path=tmp_path / "jan.db", data_dir=jan_data, actions_log_path=jan_log)
    with TestClient(jan_app) as jan_client:
        for idx in range(3):
            append_action_log(
                jan_log,
                {
                    "timestamp": f"2026-12-2{idx + 1}T10:00:00+05:30",
                    "tool": "reschedule_session",
                    "caller_id": "P001",
                    "role": "parent",
                    "student_id": "ST001",
                    "details": {"session_id": "S016", "old_start": "2027-01-05T17:30:00+05:30", "new_start": "2027-01-06T17:30:00+05:30"},
                },
            )
        # S016 for ST001 starts on 2027-01-05T17:30+05:30 (>12h after 2027-01-04T10:00).
        jan_ok = jan_client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P001",
                "role": "parent",
                "args": {"session_id": "S016", "new_datetime": "2027-01-12T17:00:00+05:30"},
            },
        )
        assert jan_ok.status_code == 200
        assert jan_ok.json()["data"]["session"]["start"] == "2027-01-12T17:00:00+05:30"
