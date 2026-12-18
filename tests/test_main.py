"""Tests for FastAPI routes, GET /tools schemas, POST /reset, and error envelopes."""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import DATA_DIR, PROJECT_ROOT, get_port
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.tables import Escalation, Feedback
from app.main import create_app
from app.tools import TOOLS


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    db_path = tmp_path / "app.db"
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(db_path=db_path, data_dir=DATA_DIR, actions_log_path=log_path)
    with TestClient(app) as test_client:
        yield test_client


def test_get_port_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PORT", raising=False)
    assert get_port() == 8000
    monkeypatch.setenv("PORT", "9123")
    assert get_port() == 9123


def test_get_tools_returns_eight_pydantic_schemas(client: TestClient) -> None:
    response = client.get("/tools")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    tools = body["data"]["tools"]
    assert [t["name"] for t in tools] == list(TOOLS.keys())
    assert len(tools) == 8

    by_name = {t["name"]: t for t in tools}
    for name, spec in TOOLS.items():
        assert by_name[name]["description"] == spec.description
        assert by_name[name]["parameters"] == spec.args_model.model_json_schema(
            by_alias=True
        )

    progress_props = by_name["get_progress"]["parameters"]["properties"]
    assert "from" in progress_props and "to" in progress_props


def test_tool_descriptions_meet_quality_bar(client: TestClient) -> None:
    tools = client.get("/tools").json()["data"]["tools"]
    for tool in tools:
        desc = tool["description"]
        assert isinstance(desc, str)
        assert len(desc) >= 200, f"Description too short for {tool['name']}"
        assert "Arguments:" in desc
        assert "Errors:" in desc
        assert "e.g." in desc


def test_all_eight_sample_calls_succeed_with_exact_data(client: TestClient) -> None:
    sample_calls = json.loads(
        (DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
    )
    assert len(sample_calls) == 8
    for entry in sample_calls:
        resp = client.post(f"/tools/{entry['tool']}", json=entry["request"])
        assert resp.status_code == 200
        assert resp.json() == entry["response"]


@pytest.mark.parametrize(
    ("tool_name", "payload"),
    [
        ("list_students", {"caller_id": "ST999", "role": "teen", "args": {"extra": 1}}),
        ("get_roadmap", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006", "extra": 1}}),
        ("list_sessions", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006", "status": "bogus_status"}}),
        ("get_progress", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006", "from": "invalid-date"}}),
        ("search_faqs", {"caller_id": "ST999", "role": "teen", "args": {}}),
        ("reschedule_session", {"caller_id": "ST005", "role": "teen", "args": {"session_id": "S003", "new_datetime": "not-a-date"}}),
        ("escalate_to_coach", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006", "reason": "bad", "summary": ""}}),
        ("log_feedback", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006", "text": ""}}),
    ],
)
def test_access_runs_before_argument_validation_for_every_tool(
    client: TestClient, tool_name: str, payload: dict[str, Any]
) -> None:
    resp = client.post(f"/tools/{tool_name}", json=payload)
    assert resp.status_code == 403
    assert resp.json()["ok"] is False
    assert resp.json()["error"]["code"] == "forbidden"


def test_validation_errors_return_400_invalid_request_not_422(
    client: TestClient,
) -> None:
    bad_body = client.post("/tools/list_students", json={"caller_id": "P001"})
    assert bad_body.status_code == 400
    assert bad_body.json()["ok"] is False
    assert bad_body.json()["error"]["code"] == "invalid_request"

    bad_json = client.post(
        "/tools/list_students",
        content="{not-json",
        headers={"Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400
    assert bad_json.json()["ok"] is False
    assert bad_json.json()["error"]["code"] == "invalid_request"

    bad_args = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST001", "role": "teen", "args": {}},
    )
    assert bad_args.status_code == 400
    assert bad_args.json()["ok"] is False
    assert bad_args.json()["error"]["code"] == "invalid_request"

    extra_arg = client.post(
        "/tools/list_students",
        json={"caller_id": "P001", "role": "parent", "args": {"extra": 1}},
    )
    assert extra_arg.status_code == 400
    assert extra_arg.json()["error"]["code"] == "invalid_request"


def test_unknown_tool_and_unknown_route_use_404_envelope(client: TestClient) -> None:
    unknown_tool = client.post(
        "/tools/does_not_exist",
        json={"caller_id": "P001", "role": "parent", "args": {}},
    )
    assert unknown_tool.status_code == 404
    assert unknown_tool.json() == {
        "ok": False,
        "error": {"code": "invalid_request", "message": "Unknown tool: does_not_exist"},
    }

    unknown_route = client.get("/no-such-route")
    assert unknown_route.status_code == 404
    assert unknown_route.json()["ok"] is False
    assert unknown_route.json()["error"]["code"] == "invalid_request"


def test_access_errors_propagate_via_envelope(client: TestClient) -> None:
    forbidden = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006"}},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["ok"] is False
    assert forbidden.json()["error"]["code"] == "forbidden"

    not_found = client.post(
        "/tools/get_roadmap",
        json={"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST999"}},
    )
    assert not_found.status_code == 404
    assert not_found.json()["ok"] is False
    assert not_found.json()["error"]["code"] == "not_found"


def test_reset_reloads_data_and_clears_action_log(tmp_path: Path) -> None:
    db_path = tmp_path / "reset.db"
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(db_path=db_path, data_dir=DATA_DIR, actions_log_path=log_path)
    with TestClient(app) as test_client:
        # Mutate state through real action tools: reschedule S005, escalate, log feedback.
        resched = test_client.post(
            "/tools/reschedule_session",
            json={
                "caller_id": "P014",
                "role": "parent",
                "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00+05:30"},
            },
        )
        assert resched.status_code == 200
        esc = test_client.post(
            "/tools/escalate_to_coach",
            json={
                "caller_id": "P009",
                "role": "parent",
                "args": {"student_id": "ST009", "reason": "schedule", "summary": "Timing clash"},
            },
        )
        assert esc.status_code == 200
        assert esc.json()["data"]["task"]["task_id"] == "T-0001"
        fb = test_client.post(
            "/tools/log_feedback",
            json={"caller_id": "ST010", "role": "teen", "args": {"student_id": "ST010", "text": "Too fast"}},
        )
        assert fb.status_code == 200
        assert fb.json()["data"]["feedback"]["feedback_id"] == "FB-0001"
        assert log_path.exists()

        factory = get_session_factory(db_path)
        try:
            with factory() as db:
                assert db.scalar(select(func.count()).select_from(Escalation)) == 1
                assert db.scalar(select(func.count()).select_from(Feedback)) == 1
        finally:
            dispose_session_factory(factory)

        reset_resp = test_client.post("/reset")
        assert reset_resp.status_code == 200
        assert reset_resp.json() == {
            "ok": True,
            "data": {
                "reset": True,
                "counts": {
                    "students": 15,
                    "parents": 15,
                    "coaches": 3,
                    "student_parents": 16,
                    "roadmaps": 14,
                    "roadmap_goals": 28,
                    "roadmap_milestones": 99,
                    "sessions": 68,
                    "progress_logs": 57,
                    "faqs": 24,
                },
            },
        }
        assert not log_path.exists()

        factory = get_session_factory(db_path)
        try:
            with factory() as db:
                assert db.scalar(select(func.count()).select_from(Escalation)) == 0
                assert db.scalar(select(func.count()).select_from(Feedback)) == 0
        finally:
            dispose_session_factory(factory)

        # Verify S005 reverted to original start and escalation counter reset to T-0001.
        sessions = test_client.post(
            "/tools/list_sessions",
            json={"caller_id": "P014", "role": "parent", "args": {"student_id": "ST014", "status": "upcoming"}},
        ).json()["data"]["sessions"]
        s005 = next(s for s in sessions if s["session_id"] == "S005")
        assert s005["start"] == "2026-12-29T16:30:00+05:30"

        esc_after = test_client.post(
            "/tools/escalate_to_coach",
            json={
                "caller_id": "P009",
                "role": "parent",
                "args": {"student_id": "ST009", "reason": "schedule", "summary": "Timing clash"},
            },
        )
        assert esc_after.json()["data"]["task"]["task_id"] == "T-0001"


def test_reset_is_idempotent_with_identical_counts(client: TestClient) -> None:
    first = client.post("/reset")
    second = client.post("/reset")
    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json() == second.json()
    assert set(first.json().keys()) == {"ok", "data"}


def test_all_http_responses_use_exact_envelope_and_hide_internals(
    client: TestClient,
) -> None:
    success_calls: list[tuple[str, dict[str, Any]]] = [
        ("list_students", {"caller_id": "ST001", "role": "teen", "args": {}}),
        ("get_roadmap", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}}),
        ("list_sessions", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}}),
        ("get_progress", {"caller_id": "ST001", "role": "teen", "args": {"student_id": "ST001"}}),
        ("search_faqs", {"caller_id": "ST001", "role": "teen", "args": {"query": "session"}}),
    ]
    for tool, payload in success_calls:
        resp = client.post(f"/tools/{tool}", json=payload)
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"ok", "data"}
        assert body["ok"] is True

    error_calls: list[tuple[str, dict[str, Any], int, str]] = [
        ("list_students", {"caller_id": "P001", "role": "parent", "args": {"name": ""}}, 400, "invalid_request"),
        ("get_roadmap", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST006"}}, 403, "forbidden"),
        ("get_roadmap", {"caller_id": "ST005", "role": "teen", "args": {"student_id": "ST999"}}, 404, "not_found"),
        (
            "reschedule_session",
            {"caller_id": "P014", "role": "parent", "args": {"session_id": "S005", "new_datetime": "2026-12-28T17:30:00"}},
            422,
            "needs_clarification",
        ),
        ("unknown_tool", {"caller_id": "P001", "role": "parent", "args": {}}, 404, "invalid_request"),
    ]
    internal_markers = ("traceback", "sqlalchemy", ".py", "select ", "build/", "alcovia.db", str(PROJECT_ROOT).lower())
    for tool, payload, status_code, error_code in error_calls:
        resp = client.post(f"/tools/{tool}", json=payload)
        assert resp.status_code == status_code
        body = resp.json()
        assert set(body.keys()) == {"ok", "error"}
        assert body["ok"] is False
        assert set(body["error"].keys()) == {"code", "message"}
        assert body["error"]["code"] == error_code
        msg = body["error"]["message"]
        assert isinstance(msg, str) and msg.strip()
        for marker in internal_markers:
            assert marker not in msg.lower()


def test_read_tools_never_create_or_append_to_action_log(tmp_path: Path) -> None:
    log_path = tmp_path / "actions_log.jsonl"
    app = create_app(
        db_path=tmp_path / "reads_only.db",
        data_dir=DATA_DIR,
        actions_log_path=log_path,
    )
    with TestClient(app) as test_client:
        read_calls: list[tuple[str, dict[str, Any]]] = [
            ("list_students", {"caller_id": "C01", "role": "coach", "args": {}}),
            ("get_roadmap", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST002"}}),
            ("list_sessions", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST008"}}),
            ("get_progress", {"caller_id": "C01", "role": "coach", "args": {"student_id": "ST012"}}),
            ("search_faqs", {"caller_id": "C01", "role": "coach", "args": {"query": "retention"}}),
        ]
        for tool, payload in read_calls:
            assert test_client.post(f"/tools/{tool}", json=payload).status_code == 200
        assert not log_path.exists()


def test_no_system_clock_or_non_deterministic_calls_in_app_and_tests() -> None:
    forbidden_attrs = {"now", "today", "utcnow", "sleep"}
    for folder in (PROJECT_ROOT / "app", PROJECT_ROOT / "tests"):
        for py_file in sorted(folder.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert alias.name != "random", f"random import found in {py_file}"
                elif isinstance(node, ast.ImportFrom):
                    assert node.module != "random", f"random import found in {py_file}"
                elif (
                    isinstance(node, ast.Attribute)
                    and node.attr in forbidden_attrs
                    and isinstance(node.value, ast.Name)
                    and node.value.id in {"datetime", "date", "time"}
                ):
                    pytest.fail(f"Forbidden {node.value.id}.{node.attr} in {py_file}")


def test_wrong_content_type_and_server_error_use_envelope_and_json_header(
    tmp_path: Path,
) -> None:
    app = create_app(
        db_path=tmp_path / "headers.db",
        data_dir=DATA_DIR,
        actions_log_path=tmp_path / "actions_log.jsonl",
    )

    @app.get("/_boom")
    def _boom() -> None:
        raise RuntimeError("boom")

    with TestClient(app, raise_server_exceptions=False) as test_client:
        wrong_ct = test_client.post(
            "/tools/list_students",
            content='{"caller_id": "P001", "role": "parent", "args": {}}',
            headers={"Content-Type": "text/plain"},
        )
        assert wrong_ct.status_code == 400
        assert wrong_ct.headers["content-type"].startswith("application/json")
        assert set(wrong_ct.json().keys()) == {"ok", "error"}
        assert wrong_ct.json()["error"]["code"] == "invalid_request"

        server_err = test_client.get("/_boom")
        assert server_err.status_code == 500
        assert server_err.headers["content-type"].startswith("application/json")
        assert server_err.json() == {
            "ok": False,
            "error": {"code": "invalid_request", "message": "Internal server error"},
        }
