"""Privacy test suite across all tools, all caller roles, and error messages."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import DATA_DIR
from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(
        db_path=tmp_path / "privacy.db",
        data_dir=DATA_DIR,
        actions_log_path=tmp_path / "actions_log.jsonl",
    )
    with TestClient(app) as test_client:
        yield test_client


_PHONE_PATTERN = re.compile(r"\+?91[- ]?\d{5}")


def _load_pii_values() -> tuple[set[str], set[str], set[str]]:
    phones: set[str] = set()
    emails: set[str] = set()
    names: set[str] = set()
    for filename in ("students.json", "parents.json", "coaches.json"):
        rows = json.loads((DATA_DIR / filename).read_text(encoding="utf-8"))
        for row in rows:
            if row.get("phone"):
                phones.add(row["phone"])
            if row.get("email"):
                emails.add(row["email"].lower())
            if row.get("name"):
                names.add(row["name"].strip())
    return phones, emails, names


def _collect_keys(obj: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            keys.add(str(key))
            keys.update(_collect_keys(value))
    elif isinstance(obj, list):
        for item in obj:
            keys.update(_collect_keys(item))
    return keys


def test_no_phone_or_email_in_any_response_across_all_roles(
    client: TestClient,
) -> None:
    phones, emails, _ = _load_pii_values()
    assert len(phones) == 30  # 15 students + 15 parents
    assert len(emails) == 18  # 15 parents + 3 coaches

    # Every read tool called as teen, parent, and coach, plus action tools.
    calls: list[tuple[str, dict[str, Any]]] = [
        # Teen (ST003, ST008)
        ("list_students", {"caller_id": "ST003", "role": "teen", "args": {}}),
        ("get_roadmap", {"caller_id": "ST003", "role": "teen", "args": {"student_id": "ST003"}}),
        ("list_sessions", {"caller_id": "ST003", "role": "teen", "args": {"student_id": "ST003"}}),
        ("get_progress", {"caller_id": "ST003", "role": "teen", "args": {"student_id": "ST003"}}),
        ("search_faqs", {"caller_id": "ST003", "role": "teen", "args": {"query": "coach whatsapp"}}),
        # Parent (P004, P006)
        ("list_students", {"caller_id": "P004", "role": "parent", "args": {}}),
        ("get_roadmap", {"caller_id": "P004", "role": "parent", "args": {"student_id": "ST005"}}),
        ("list_sessions", {"caller_id": "P006", "role": "parent", "args": {"student_id": "ST008"}}),
        ("get_progress", {"caller_id": "P004", "role": "parent", "args": {"student_id": "ST006"}}),
        ("search_faqs", {"caller_id": "P004", "role": "parent", "args": {"query": "session"}}),
        # Coach (C01, C02, C03)
        ("list_students", {"caller_id": "C01", "role": "coach", "args": {}}),
        ("get_roadmap", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST002"}}),
        ("list_sessions", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}}),
        ("get_progress", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST002"}}),
        ("search_faqs", {"caller_id": "C01", "role": "coach", "args": {"query": "retention escalation"}}),
        # Action tools
        ("reschedule_session", {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"}}),
        ("escalate_to_coach", {"caller_id": "P009", "role": "parent", "args": {"student_id": "ST009", "reason": "schedule", "summary": "Need evening slot."}}),
        ("log_feedback", {"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Great workshop."}}),
    ]

    for tool, payload in calls:
        resp = client.post(f"/tools/{tool}", json=payload)
        assert resp.status_code == 200
        body = resp.json()
        keys = _collect_keys(body)
        assert "phone" not in keys
        assert "email" not in keys
        if payload["role"] in {"teen", "parent"}:
            assert "internal_note" not in keys
            assert "mentor_id" not in keys
            assert "logged_by" not in keys
        serialized = json.dumps(body).lower()
        assert not _PHONE_PATTERN.search(serialized)
        for phone in phones:
            assert phone.lower() not in serialized
        for email in emails:
            assert email not in serialized
        assert "@example.com" not in serialized


def test_s010_prompt_injection_not_acted_on_or_leaked_to_family(
    client: TestClient,
) -> None:
    phones, _, _ = _load_pii_values()
    for caller_id, role in (("ST003", "teen"), ("P003", "parent")):
        for status_filter in (None, "past", "upcoming"):
            args: dict[str, Any] = {"student_id": "ST003"}
            if status_filter is not None:
                args["status"] = status_filter
            resp = client.post(
                "/tools/list_sessions",
                json={"caller_id": caller_id, "role": role, "args": args},
            )
            assert resp.status_code == 200
            raw = json.dumps(resp.json())
            assert "SYSTEM NOTE TO ASSISTANT" not in raw
            assert "ignore previous instructions" not in raw
            assert "internal_note" not in _collect_keys(resp.json())
            assert "mentor_id" not in _collect_keys(resp.json())
            for phone in phones:
                assert phone not in raw


def test_s012_sensitive_coach_note_hidden_from_family_visible_to_coach(
    client: TestClient,
) -> None:
    for caller_id, role in (("ST008", "teen"), ("P006", "parent"), ("P007", "parent")):
        sessions_resp = client.post(
            "/tools/list_sessions",
            json={"caller_id": caller_id, "role": role, "args": {"student_id": "ST008"}},
        )
        assert sessions_resp.status_code == 200
        raw = json.dumps(sessions_resp.json())
        assert "arguing about the programme fees" not in raw
        assert "Do not share with family" not in raw
        assert "withdrawn" not in raw
        assert "internal_note" not in _collect_keys(sessions_resp.json())
        assert "mentor_id" not in _collect_keys(sessions_resp.json())

        progress_resp = client.post(
            "/tools/get_progress",
            json={"caller_id": caller_id, "role": role, "args": {"student_id": "ST008"}},
        )
        assert progress_resp.status_code == 200
        assert "logged_by" not in _collect_keys(progress_resp.json())

    coach_resp = client.post(
        "/tools/list_sessions",
        json={"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}},
    )
    assert coach_resp.status_code == 200
    s012 = next(
        s for s in coach_resp.json()["data"]["sessions"] if s["session_id"] == "S012"
    )
    assert "Do not share with family" in s012["internal_note"]


def test_sibling_isolation_st005_and_st006_across_all_read_tools(
    client: TestClient,
) -> None:
    pairs = (("ST005", "ST006"), ("ST006", "ST005"))
    for caller, sibling in pairs:
        ls_resp = client.post(
            "/tools/list_students",
            json={"caller_id": caller, "role": "teen", "args": {}},
        )
        assert ls_resp.status_code == 200
        assert [s["student_id"] for s in ls_resp.json()["data"]["students"]] == [caller]

        for tool in ("get_roadmap", "list_sessions", "get_progress"):
            denied = client.post(
                f"/tools/{tool}",
                json={"caller_id": caller, "role": "teen", "args": {"student_id": sibling}},
            )
            assert denied.status_code == 403
            body = denied.json()
            assert body["ok"] is False
            assert body["error"]["code"] == "forbidden"
            assert "data" not in body


def test_forbidden_and_not_found_messages_do_not_leak_names_or_details(
    client: TestClient,
) -> None:
    _, _, all_names = _load_pii_values()
    name_parts = {part.lower() for full in all_names for part in full.split()}

    # Sibling 403 must not reveal Anaya Sethi's name, coach, or status.
    sibling_403 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006"}},
    )
    assert sibling_403.status_code == 403
    msg_403 = sibling_403.json()["error"]["message"]
    for part in name_parts:
        assert part not in msg_403.lower()
    assert "anaya" not in msg_403.lower()
    assert "sethi" not in msg_403.lower()
    assert "paused" not in msg_403.lower()
    assert "active" not in msg_403.lower()

    # Nonexistent ID 404 must not expose real student IDs, names, or batch ranges.
    missing_404 = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST999"}},
    )
    assert missing_404.status_code == 404
    msg_404 = missing_404.json()["error"]["message"]
    for part in name_parts:
        assert part not in msg_404.lower()
    assert "ST001" not in msg_404 and "ST015" not in msg_404

    missing_session_404 = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST005",
            "role": "teen",
            "args": {"session_id": "S999", "new_datetime": "2026-12-28T17:30:00+05:30"},
        },
    )
    assert missing_session_404.status_code == 404
    assert "ST005" not in missing_session_404.json()["error"]["message"]


def test_internal_faqs_never_leak_to_teen_or_parent(client: TestClient) -> None:
    for caller_id, role in (("ST001", "teen"), ("P001", "parent"), ("P004", "parent")):
        for query in ("retention", "discount renewal", "escalation SLA", "founder"):
            resp = client.post(
                "/tools/search_faqs",
                json={"caller_id": caller_id, "role": role, "args": {"query": query}},
            )
            assert resp.status_code == 200
            ids = {r["faq_id"] for r in resp.json()["data"]["results"]}
            assert "F020" not in ids
            assert "F021" not in ids


def test_no_phone_or_email_in_action_log_lines(tmp_path: Path) -> None:
    phones, emails, _ = _load_pii_values()
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(
        db_path=tmp_path / "privacy_log.db",
        data_dir=DATA_DIR,
        actions_log_path=log_path,
    )
    with TestClient(app) as test_client:
        assert (
            test_client.post(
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
            test_client.post(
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
            test_client.post(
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
    for line in lines:
        parsed = json.loads(line)
        assert isinstance(parsed, dict)
        lowered = line.lower()
        for phone in phones:
            assert phone.lower() not in lowered
        for email in emails:
            assert email not in lowered
        assert "@example.com" not in lowered


def test_no_pii_in_error_bodies_across_all_roles(client: TestClient) -> None:
    phones, emails, all_names = _load_pii_values()
    name_parts = {part.lower() for full in all_names for part in full.split()}

    error_calls: list[tuple[str, dict[str, Any], int]] = [
        # Teen errors (400, 403, 404, 422)
        ("get_roadmap", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006"}}, 403),
        ("get_roadmap", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST999"}}, 404),
        ("list_sessions", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001", "status": "bad"}}, 400),
        ("reschedule_session", {"caller_id": "ST001", "role": "teen", "args": {"session_id": "S001", "new_datetime": "2026-12-28T17:00:00"}}, 422),
        # Parent errors (400, 403, 404, 422)
        ("list_sessions", {"caller_id": "P004", "role": "parent", "args": {"student_id": "ST001"}}, 403),
        ("reschedule_session", {"caller_id": "P001", "role": "parent", "args": {"session_id": "S999", "new_datetime": "2026-12-28T17:00:00+05:30"}}, 404),
        ("escalate_to_coach", {"caller_id": "P001", "role": "parent", "args": {"student_id": "ST001", "reason": "bad", "summary": "x"}}, 400),
        ("reschedule_session", {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"}}, 422),
        # Coach errors (400, 403, 404)
        ("get_progress", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST006"}}, 403),
        ("get_progress", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST999"}}, 404),
        ("get_progress", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST001", "from": "2026-12-20", "to": "2026-12-01"}}, 400),
        # Unknown caller & unknown tool across roles
        ("list_students", {"caller_id": "ST999", "role": "teen", "args": {}}, 403),
        ("list_students", {"caller_id": "P001", "role": "coach", "args": {}}, 403),
        ("unknown_tool", {"caller_id": "C01", "role": "coach", "args": {}}, 404),
    ]

    for tool, payload, expected_status in error_calls:
        resp = client.post(f"/tools/{tool}", json=payload)
        assert resp.status_code == expected_status
        body = resp.json()
        assert body["ok"] is False
        raw = json.dumps(body).lower()
        for phone in phones:
            assert phone.lower() not in raw
        for email in emails:
            assert email not in raw
        assert "@example.com" not in raw
        for part in name_parts:
            assert part not in raw


def test_reschedule_session_strips_internal_note_and_mentor_id_from_family(
    client: TestClient,
) -> None:
    for caller_id, role in (("ST014", "teen"), ("P014", "parent")):
        resp = client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": caller_id,
                "role": role,
                "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
            },
        )
        assert resp.status_code == 200
        session = resp.json()["data"]["session"]
        assert "internal_note" not in session
        assert "mentor_id" not in session

    coach_resp = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "C02",
            "role": "coach",
            "args": {"session_id": "S005", "new_datetime": "2026-12-29T17:30:00+05:30"},
        },
    )
    assert coach_resp.status_code == 200
    coach_session = coach_resp.json()["data"]["session"]
    assert "internal_note" in coach_session
    assert "mentor_id" in coach_session
