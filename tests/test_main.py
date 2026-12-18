"""Tests for FastAPI routes, GET /tools schemas, POST /reset, and error envelopes."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import DATA_DIR, get_port
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.tables import Student
from app.main import create_app
from app.tools import TOOLS

_UNIMPLEMENTED_TOOLS = ("reschedule_session", "escalate_to_coach", "log_feedback")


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


def test_unimplemented_action_tools_fail_loudly(client: TestClient) -> None:
    sample_calls = json.loads(
        (DATA_DIR / "sample_calls.json").read_text(encoding="utf-8")
    )
    by_tool = {entry["tool"]: entry["request"] for entry in sample_calls}
    for tool_name in _UNIMPLEMENTED_TOOLS:
        resp = client.post(f"/tools/{tool_name}", json=by_tool[tool_name])
        assert resp.status_code == 500
        body = resp.json()
        assert body["ok"] is False
        assert "not implemented" in body["error"]["message"].lower()


def test_access_runs_before_argument_validation(client: TestClient) -> None:
    # Out-of-scope target with invalid enum arg must return 403 forbidden, not 400.
    out_of_scope_bad_enum = client.post(
        "/tools/list_sessions",
        json={
            "caller_id": "ST005",
            "role": "teen",
            "args": {"student_id": "ST006", "status": "bogus_status"},
        },
    )
    assert out_of_scope_bad_enum.status_code == 403
    assert out_of_scope_bad_enum.json()["error"]["code"] == "forbidden"

    # Out-of-scope session with invalid datetime must return 403 forbidden, not 400/500.
    out_of_scope_action = client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": "ST005",
            "role": "teen",
            "args": {"session_id": "S003", "new_datetime": "not-a-date"},
        },
    )
    assert out_of_scope_action.status_code == 403
    assert out_of_scope_action.json()["error"]["code"] == "forbidden"

    # Unknown caller with invalid progress date must return 403 forbidden, not 400.
    unknown_caller = client.post(
        "/tools/get_progress",
        json={
            "caller_id": "ST999",
            "role": "teen",
            "args": {"student_id": "ST001", "from": "invalid-date"},
        },
    )
    assert unknown_caller.status_code == 403
    assert unknown_caller.json()["error"]["code"] == "forbidden"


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
        log_path.write_text('{"tool": "log_feedback"}\n', encoding="utf-8")
        factory = get_session_factory(db_path)
        try:
            with factory() as db, db.begin():
                student = db.get(Student, "ST001")
                assert student is not None
                student.name = "Mutated Name"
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
                restored = db.get(Student, "ST001")
                assert restored is not None
                assert restored.name == "Ishaan Verma"
        finally:
            dispose_session_factory(factory)
