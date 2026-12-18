"""End-to-end tests for the five read tools via HTTP endpoints."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import DATA_DIR
from app.main import create_app

_READ_TOOLS = (
    "list_students",
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "search_faqs",
)


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        db_path=tmp_path / "read_tools.db",
        data_dir=DATA_DIR,
        actions_log_path=tmp_path / "actions_log.jsonl",
    )
    with TestClient(app) as test_client:
        yield test_client


def test_sample_calls_read_tools_exact_data_match(client: TestClient) -> None:
    sample_calls = json.loads(
        (DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
    )
    matched = 0
    for entry in sample_calls:
        if entry["tool"] not in _READ_TOOLS:
            continue
        resp = client.post(f"/tools/{entry['tool']}", json=entry["request"])
        assert resp.status_code == 200
        assert resp.json() == entry["response"]
        matched += 1
    assert matched == 5


def test_list_students_scope_filter_and_no_pii(client: TestClient) -> None:
    # Parent P004 sees both siblings ST005 and ST006.
    p004_resp = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {}},
    )
    assert p004_resp.status_code == 200
    students = p004_resp.json()["data"]["students"]
    assert [s["student_id"] for s in students] == ["ST005", "ST006"]
    for student in students:
        assert set(student.keys()) == {
            "student_id",
            "name",
            "grade",
            "coach_id",
            "status",
        }
        assert "phone" not in student
        assert "email" not in student

    # Name filter within scope.
    filtered = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {"name": "anaya"}},
    )
    assert [s["student_id"] for s in filtered.json()["data"]["students"]] == ["ST006"]

    # Name matching nothing in scope returns empty list (not Ishaan Verma from ST001).
    empty_match = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {"name": "Ishaan"}},
    )
    assert empty_match.status_code == 200
    assert empty_match.json()["data"] == {"students": []}

    # Normalised ST011 name for coach C02.
    c02_filter = client.post(
        "/tools/list_students",
        json={"caller_id": "C02", "role": "coach", "args": {"name": "Aarav Khanna"}},
    )
    assert [s["name"] for s in c02_filter.json()["data"]["students"]] == ["Aarav Khanna"]

    # Blank name filter rejected with 400.
    blank = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {"name": "   "}},
    )
    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "invalid_request"


def test_get_roadmap_recorded_status_and_st015_empty_with_message(
    client: TestClient,
) -> None:
    # ST002 preserves recorded 'done' status even though L057 conflicts.
    st002 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "P002", "role": "parent", "args": {"student_id": "ST002"}},
    )
    assert st002.status_code == 200
    data = st002.json()["data"]
    assert data["updated_at"] == "2026-12-01"
    m2 = data["goals"][0]["milestones"][1]
    assert m2 == {
        "milestone_id": "ST002-G1-M2",
        "title": "Build the first prototype",
        "status": "done",
        "due_date": "2026-12-17",
    }

    # ST015 has no roadmap: return empty goals and an explanatory message.
    st015 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST015", "role": "teen", "args": {"student_id": "ST015"}},
    )
    assert st015.status_code == 200
    st015_data = st015.json()["data"]
    assert st015_data["student_id"] == "ST015"
    assert st015_data["updated_at"] is None
    assert st015_data["goals"] == []
    assert isinstance(st015_data["message"], str) and st015_data["message"]


def test_list_sessions_ist_sorting_past_s006_and_internal_stripping(
    client: TestClient,
) -> None:
    # S007 (UTC Z) converted to +05:30 IST and appears in upcoming.
    st007_upcoming = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST007",
            "role": "teen",
            "args": {"student_id": "ST007", "status": "upcoming"},
        },
    )
    sessions_st007 = st007_upcoming.json()["data"]["sessions"]
    assert [s["session_id"] for s in sessions_st007] == ["S007", "S040"]
    assert sessions_st007[0]["start"] == "2026-12-21T11:30:00+05:30"

    # S006 (past scheduled) is treated as past, not upcoming.
    st002_past = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "P002",
            "role": "parent",
            "args": {"student_id": "ST002", "status": "past"},
        },
    )
    past_ids = [s["session_id"] for s in st002_past.json()["data"]["sessions"]]
    assert "S006" in past_ids
    s006 = next(s for s in st002_past.json()["data"]["sessions"] if s["session_id"] == "S006")
    assert s006["status"] == "scheduled"
    assert s006["summary"] == "Worked on talk structure."
    assert "internal_note" not in s006 and "mentor_id" not in s006

    st002_upcoming = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "P002",
            "role": "parent",
            "args": {"student_id": "ST002", "status": "upcoming"},
        },
    )
    assert [s["session_id"] for s in st002_upcoming.json()["data"]["sessions"]] == ["S020"]

    # Cancelled future session S009 excluded from upcoming & past, included when omitted.
    st004_all = client.post(
        "/tools/list_sessions",
        json={"caller_id": "ST004", "role": "teen", "args": {"student_id": "ST004"}},
    )
    assert [s["session_id"] for s in st004_all.json()["data"]["sessions"]][-2:] == [
        "S009",
        "S028",
    ]
    st004_up = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST004",
            "role": "teen",
            "args": {"student_id": "ST004", "status": "upcoming"},
        },
    )
    assert [s["session_id"] for s in st004_up.json()["data"]["sessions"]] == ["S028"]

    # Family never sees internal_note or mentor_id (S010 injection, S012 sensitive note).
    p006 = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P006", "role": "parent", "args": {"student_id": "ST008"}},
    )
    for session in p006.json()["data"]["sessions"]:
        assert "internal_note" not in session
        assert "mentor_id" not in session

    # Coach C01 DOES see internal_note and mentor_id for ST008.
    c01 = client.post(
        "/tools/list_sessions",
        json={"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}},
    )
    s012 = next(s for s in c01.json()["data"]["sessions"] if s["session_id"] == "S012")
    assert "mentor_id" in s012
    assert "Do not share with family" in s012["internal_note"]


def test_get_progress_inclusive_dates_sorting_and_logged_by_visibility(
    client: TestClient,
) -> None:
    # ST006 has slash-date L023 (07/12/2026 -> 2026-12-07); parent must not see logged_by.
    parent_resp = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P004",
            "role": "parent",
            "args": {"student_id": "ST006", "from": "2026-11-14", "to": "2026-12-07"},
        },
    )
    assert parent_resp.status_code == 200
    entries = parent_resp.json()["data"]["entries"]
    assert [(e["log_id"], e["date"]) for e in entries] == [
        ("L022", "2026-11-14"),
        ("L023", "2026-12-07"),
    ]
    assert all("logged_by" not in e for e in entries)

    # Coach sees logged_by.
    coach_resp = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "C02",
            "role": "coach",
            "args": {"student_id": "ST006", "from": "2026-12-07", "to": "2026-12-07"},
        },
    )
    assert coach_resp.json()["data"]["entries"] == [
        {
            "log_id": "L023",
            "student_id": "ST006",
            "date": "2026-12-07",
            "text": "Finished user interviews and summarised findings.",
            "logged_by": "C02",
        }
    ]

    # from after to returns 400 invalid_request.
    bad_range = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P004",
            "role": "parent",
            "args": {"student_id": "ST006", "from": "2026-12-10", "to": "2026-12-01"},
        },
    )
    assert bad_range.status_code == 400
    assert bad_range.json()["error"]["code"] == "invalid_request"


def test_search_faqs_audience_and_newer_entry_first(client: TestClient) -> None:
    # Newer entry first for duplicate reschedule & refund questions.
    resched = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"query": "how do I reschedule a session"},
        },
    )
    resched_ids = [r["faq_id"] for r in resched.json()["data"]["results"]]
    assert resched_ids[:2] == ["F017", "F002"]

    refund = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"query": "refund policy"},
        },
    )
    refund_ids = [r["faq_id"] for r in refund.json()["data"]["results"]]
    assert refund_ids[:2] == ["F018", "F003"]

    # Internal FAQs (F020, F021) hidden from teen/parent, visible to coach.
    teen_retention = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"query": "retention"},
        },
    )
    assert teen_retention.json()["data"]["results"] == []

    teen_discount = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"query": "retention discount"},
        },
    )
    assert "F020" not in [r["faq_id"] for r in teen_discount.json()["data"]["results"]]

    parent_internal = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"query": "escalation SLA"},
        },
    )
    assert "F021" not in [r["faq_id"] for r in parent_internal.json()["data"]["results"]]

    coach_retention = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "C01",
            "role": "coach",
            "args": {"query": "retention discount"},
        },
    )
    assert [r["faq_id"] for r in coach_retention.json()["data"]["results"]] == ["F020"]

    coach_sla = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "C01",
            "role": "coach",
            "args": {"query": "escalation SLA"},
        },
    )
    assert [r["faq_id"] for r in coach_sla.json()["data"]["results"]] == ["F021"]

    # Empty query rejected with 400.
    empty_query = client.post(
        "/tools/search_faqs",
        json={"caller_id": "ST001", "role": "teen", "args": {"query": "   "}},
    )
    assert empty_query.status_code == 400
    assert empty_query.json()["error"]["code"] == "invalid_request"
