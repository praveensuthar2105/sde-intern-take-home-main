"""End-to-end tests for the five read tools via HTTP endpoints."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import DATA_DIR, IST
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

    # Normalised ST011 name for coach C02, including internal extra whitespace.
    for query_name in ("Aarav Khanna", "Aarav   Khanna"):
        c02_filter = client.post(
            "/tools/list_students",
            json={"caller_id": "C02", "role": "coach", "args": {"name": query_name}},
        )
        assert [s["name"] for s in c02_filter.json()["data"]["students"]] == ["Aarav Khanna"]

    # Blank name filter rejected with 400.
    blank = client.post(
        "/tools/list_students",
        json={"caller_id": "P004", "role": "parent", "args": {"name": "   "}},
    )
    assert blank.status_code == 400
    assert blank.json()["error"]["code"] == "invalid_request"


def test_get_roadmap_recorded_status_conflict_flag_and_st015_empty(
    client: TestClient,
) -> None:
    # ST001 has no conflicts and omits conflicts key (matching sample_calls.json).
    st001 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}},
    )
    assert st001.status_code == 200
    assert "conflicts" not in st001.json()["data"]

    # ST002 preserves recorded 'done' status AND flags L057 vs ST002-G1-M2 conflict.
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
    assert data["conflicts"] == [
        {
            "milestone_id": "ST002-G1-M2",
            "log_id": "L057",
            "date": "2026-12-18",
            "detail": (
                "Log L057 (2026-12-18) reports pending work for "
                "done milestone ST002-G1-M2 (Build the first prototype)."
            ),
        }
    ]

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

    # Slash dates are rejected on get_progress API inputs (only YYYY-MM-DD is accepted).
    slash_date = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P012",
            "role": "parent",
            "args": {"student_id": "ST012", "from": "12/12/2026"},
        },
    )
    assert slash_date.status_code == 400
    assert slash_date.json()["error"]["code"] == "invalid_request"


def test_search_faqs_audience_and_newest_entry_only(client: TestClient) -> None:
    # REQ-5.5.3: only the newest updated_at entry is returned for duplicate questions.
    resched = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"query": "how do I reschedule a session"},
        },
    )
    resched_ids = [r["faq_id"] for r in resched.json()["data"]["results"]]
    assert resched_ids == ["F017"]
    assert "F002" not in resched_ids

    # Superseded 24-hour policy (F002) is never surfaced.
    old_notice = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"query": "24 hours reschedule"},
        },
    )
    assert "F002" not in [r["faq_id"] for r in old_notice.json()["data"]["results"]]

    refund = client.post(
        "/tools/search_faqs",
        json={
            "caller_id": "P001",
            "role": "parent",
            "args": {"query": "refund policy"},
        },
    )
    refund_ids = [r["faq_id"] for r in refund.json()["data"]["results"]]
    assert refund_ids == ["F018"]
    assert "F003" not in refund_ids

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


@pytest.mark.parametrize(
    ("caller_id", "role", "own_student", "other_student"),
    [
        ("P001", "parent", "ST001", "ST002"),
        ("ST001", "teen", "ST001", "ST002"),
        ("P012", "parent", "ST012", "ST011"),
        ("ST004", "teen", "ST004", "ST003"),
        ("P014", "parent", "ST014", "ST015"),
        ("P009", "parent", "ST009", "ST010"),
        ("ST010", "teen", "ST010", "ST009"),
    ],
)
def test_sample_caller_targets_allowed_and_cross_targets_forbidden(
    client: TestClient,
    caller_id: str,
    role: str,
    own_student: str,
    other_student: str,
) -> None:
    allowed = client.post(
        "/tools/list_sessions",
        json={"caller_id": caller_id, "role": role, "args": {"student_id": own_student}},
    )
    assert allowed.status_code == 200
    assert all(s["student_id"] == own_student for s in allowed.json()["data"]["sessions"])

    denied = client.post(
        "/tools/list_sessions",
        json={"caller_id": caller_id, "role": role, "args": {"student_id": other_student}},
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize("teen_id", ["ST001", "ST005", "ST006", "ST013", "ST015"])
def test_teen_list_students_returns_only_own_record(
    client: TestClient, teen_id: str
) -> None:
    resp = client.post(
        "/tools/list_students",
        json={"caller_id": teen_id, "role": "teen", "args": {}},
    )
    assert resp.status_code == 200
    students = resp.json()["data"]["students"]
    assert [s["student_id"] for s in students] == [teen_id]


@pytest.mark.parametrize(
    ("caller_id", "role"),
    [("ST013", "teen"), ("P013", "parent"), ("C03", "coach")],
)
def test_paused_st013_remains_readable_by_teen_parent_and_coach(
    client: TestClient, caller_id: str, role: str
) -> None:
    ls = client.post(
        "/tools/list_students",
        json={"caller_id": caller_id, "role": role, "args": {"name": "Arjun"}},
    )
    assert ls.status_code == 200
    assert ls.json()["data"]["students"][0]["status"] == "paused"

    for tool in ("get_roadmap", "list_sessions", "get_progress"):
        resp = client.post(
            f"/tools/{tool}",
            json={"caller_id": caller_id, "role": role, "args": {"student_id": "ST013"}},
        )
        assert resp.status_code == 200
        if tool == "get_roadmap":
            rm = resp.json()["data"]
            assert rm["student_id"] == "ST013"
            assert len(rm["goals"]) == 2


@pytest.mark.parametrize(
    ("padded_caller", "role", "expected_student"),
    [
        (" ST001 ", "teen", "ST001"),
        ("  st001  ", "teen", "ST001"),
        ("  p001 ", "parent", "ST001"),
        (" c01 ", "coach", "ST001"),
    ],
)
def test_padded_caller_ids_normalise_across_read_tools(
    client: TestClient,
    padded_caller: str,
    role: str,
    expected_student: str,
) -> None:
    ls = client.post(
        "/tools/list_students",
        json={"caller_id": padded_caller, "role": role, "args": {}},
    )
    assert ls.status_code == 200
    assert expected_student in [s["student_id"] for s in ls.json()["data"]["students"]]

    rm = client.post(
        "/tools/get_roadmap",
        json={
            "caller_id": padded_caller,
            "role": role,
            "args": {"student_id": f" {expected_student.lower()} "},
        },
    )
    assert rm.status_code == 200
    assert rm.json()["data"]["student_id"] == expected_student


def test_list_sessions_invalid_status_returns_400_and_matches_sessions_json(
    client: TestClient,
) -> None:
    bad_status = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST001",
            "role": "teen",
            "args": {"student_id": "ST001", "status": "bogus"},
        },
    )
    assert bad_status.status_code == 400
    assert bad_status.json()["error"]["code"] == "invalid_request"

    # Compare full omitted session list for ST008 (family) directly against data/sessions.json.
    raw_sessions = json.loads((DATA_DIR / "sessions.json").read_text(encoding="utf-8"))
    expected = sorted(
        (s for s in raw_sessions if s["student_id"].upper() == "ST008"),
        key=lambda s: (datetime.fromisoformat(s["start"]), s["session_id"]),
    )
    resp = client.post(
        "/tools/list_sessions",
        json={"caller_id": "P006", "role": "parent", "args": {"student_id": "ST008"}},
    )
    assert resp.status_code == 200
    actual = resp.json()["data"]["sessions"]
    assert [s["session_id"] for s in actual] == [s["session_id"] for s in expected]
    for got, src in zip(actual, expected, strict=True):
        expected_ist = datetime.fromisoformat(src["start"]).astimezone(IST).isoformat(timespec="seconds")
        raw_summary = src["summary_for_family"]
        expected_summary = raw_summary if raw_summary and raw_summary.strip() else None
        assert got == {
            "session_id": src["session_id"],
            "student_id": "ST008",
            "type": src["type"],
            "mentor_name": src["mentor_name"],
            "start": expected_ist,
            "duration_min": src["duration_min"],
            "status": src["status"],
            "summary": expected_summary,
        }


def test_get_progress_date_boundaries_invalid_calendar_dates_and_l010(
    client: TestClient,
) -> None:
    for bad_key, bad_val in (
        ("from", "2026-02-30"),
        ("to", "2026-02-30"),
        ("from", "2026-13-01"),
        ("to", "12/12/2026"),
    ):
        resp = client.post(
            "/tools/get_progress",
            json={
                "caller_id": "P012",
                "role": "parent",
                "args": {"student_id": "ST012", bad_key: bad_val},
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "invalid_request"

    # Single-bound filtering (from-only and to-only) on ST012.
    from_only = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P012",
            "role": "parent",
            "args": {"student_id": "ST012", "from": "2026-12-10"},
        },
    )
    assert [e["log_id"] for e in from_only.json()["data"]["entries"]] == ["L047", "L048"]

    to_only = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "P012",
            "role": "parent",
            "args": {"student_id": "ST012", "to": "2026-12-05"},
        },
    )
    assert [e["log_id"] for e in to_only.json()["data"]["entries"]] == ["L045", "L046"]

    # L010 has lowercase "st003" in progress_logs.json and must return canonical "ST003".
    raw_logs = json.loads((DATA_DIR / "progress_logs.json").read_text(encoding="utf-8"))
    src_l010 = next(row for row in raw_logs if row["log_id"] == "L010")
    st003_resp = client.post(
        "/tools/get_progress",
        json={"caller_id": "C02", "role": "coach", "args": {"student_id": "ST003"}},
    )
    assert st003_resp.status_code == 200
    got_l010 = next(e for e in st003_resp.json()["data"]["entries"] if e["log_id"] == "L010")
    assert got_l010["student_id"] == "ST003"
    assert got_l010["text"] == src_l010["text"]
    assert got_l010["logged_by"] == src_l010["logged_by"]


def test_search_faqs_empty_query_and_no_match_empty_results(client: TestClient) -> None:
    empty = client.post(
        "/tools/search_faqs",
        json={"caller_id": "ST004", "role": "teen", "args": {"query": ""}},
    )
    assert empty.status_code == 400
    assert empty.json()["error"]["code"] == "invalid_request"

    for caller_id, role in (("ST004", "teen"), ("P001", "parent"), ("C01", "coach")):
        no_match = client.post(
            "/tools/search_faqs",
            json={"caller_id": caller_id, "role": role, "args": {"query": "zzzxxyyqqq"}},
        )
        assert no_match.status_code == 200
        assert no_match.json()["data"] == {"results": []}


def test_search_faqs_multi_term_requires_all_significant_words(client: TestClient) -> None:
    # Defect 6.6: "retention discount" must NOT fall back to sibling discount (F015) for families.
    for caller_id, role in (("ST004", "teen"), ("P001", "parent")):
        resp = client.post(
            "/tools/search_faqs",
            json={"caller_id": caller_id, "role": role, "args": {"query": "retention discount"}},
        )
        assert resp.status_code == 200
        assert resp.json()["data"] == {"results": []}

    coach_resp = client.post(
        "/tools/search_faqs",
        json={"caller_id": "C01", "role": "coach", "args": {"query": "retention discount"}},
    )
    assert [r["faq_id"] for r in coach_resp.json()["data"]["results"]] == ["F020"]

    sibling_resp = client.post(
        "/tools/search_faqs",
        json={"caller_id": "ST004", "role": "teen", "args": {"query": "sibling discount"}},
    )
    assert [r["faq_id"] for r in sibling_resp.json()["data"]["results"]] == ["F015"]

    # Confirm 6.1, 6.4, and 6.5 (plus internal extra whitespace) still match expected entries.
    for query, expected_id in (
        ("how   long   is a mentor session", "F004"),
        ("reschedule a session", "F017"),
        ("refund policy", "F018"),
    ):
        resp = client.post(
            "/tools/search_faqs",
            json={"caller_id": "ST004", "role": "teen", "args": {"query": query}},
        )
        assert [r["faq_id"] for r in resp.json()["data"]["results"]] == [expected_id]
