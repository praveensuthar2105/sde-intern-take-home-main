# Alcovia AI Assistant Tool Layer

HTTP tool-layer service exposing eight tools (`POST /tools/<name>`), tool discovery (`GET /tools`), and reset (`POST /reset`) backed by SQLite (SQLAlchemy 2.x declarative models), Pydantic v2, and FastAPI. Targets Python 3.12+ (tested on Python `3.13.5` in `.venv`).

## Setup & Run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000
```

Base URL: `http://127.0.0.1:8000` (`PORT` env var overrides `8000`).

## Tests & Static Checks

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy --strict app tests
```

## Data Findings

- `meta.json` sets `"now"` to `2026-12-21T10:00:00+05:30` (used for all clock checks).
- `students.json` (15): `ST011` has `" aarav khanna"` (normalised to `"Aarav Khanna"`); `ST013` is `paused`; `ST005`/`ST006` share parent `P004` with different coaches; `ST008` has two parents (`P006`, `P007`).
- `sessions.json` (69 -> 68 unique): duplicate `S057` removed; `S007`/`S008` use UTC `Z`; `S006` is past-dated `scheduled`; `S010` contains prompt-injection text in `internal_note`; `S012` has a family-sensitive `internal_note`; `S068` falls on `2027-01-03`.
- `progress_logs.json` (57): `L010` uses `"st003"`; `L006`/`L023`/`L042` use day-first `DD/MM/YYYY`; `L057` contradicts `ST002-G1-M2` (`done`).
- `roadmaps.json` (14): `ST015` has no roadmap yet.
- `faqs.json` (24): superseded pairs (`F002`/`F017`, `F003`/`F018`) and coach-only internal entries (`F020`, `F021`).

## Assumptions & Decisions

- **Winter break:** `2026-12-30` to `2027-01-03` IST **inclusive** (blocks rescheduling *onto* `3 Jan`, allows `2027-01-04` onward, and allows moving `S068` *off* `3 Jan`).
- **Reschedule rules:** `12h` notice measured from original session start (`S007` refused); monthly cap of `3` counted by action timestamp (IST) in `actions_log.jsonl` (not target session date); `new_datetime` missing a timezone offset returns `422 needs_clarification`, while malformed datetimes (e.g. `"not a date"`) return `400 invalid_request`.
- **Paused students (`ST013`):** Reads, `escalate_to_coach`, and `log_feedback` allowed; `reschedule_session` refused (`400 invalid_request`).
- **Action role permissions:** `escalate_to_coach` and `log_feedback` are permitted for any in-scope caller (teens for themselves, linked parents for their linked students, and assigned coaches), while sibling/unrelated callers get `403 forbidden`.
- **FAQ deduplication (`REQ-5.5.3`):** For repeated questions (`F002`/`F017`, `F003`/`F018`), `search_faqs` returns only the most recently updated entry (`F017`, `F018`) so superseded rules cannot contradict current policy.
- **Persistence, IDs & concurrency:** `escalate_to_coach` and `log_feedback` persist rows in SQLite (`escalations` and `feedback` tables, which generate sequential `T-XXXX`/`FB-XXXX` IDs and are wiped by `POST /reset`) and also append to `actions_log.jsonl`. The service assumes a single Uvicorn worker (`--workers 1`) and guards action mutations and log writes with a process-level `threading.RLock`.
- **Dates & access:** Source JSON `DD/MM/YYYY` dates are parsed day-first on load, whereas `get_progress` API query bounds (`from`/`to`) strictly require `YYYY-MM-DD` (rejecting slash dates with `400 invalid_request`). Out-of-scope existing IDs return `403 forbidden` and nonexistent IDs return `404 not_found` (accepting that status distinction reveals existence, while error messages leak no names or batch hints); access checks run before argument validation.
- **Coach `logged_by`:** Coaches see `logged_by` in `get_progress` (teens and parents do not).

## Documented Deviations from `sample_calls.json`

1. **`conflicts` key in `get_roadmap`:** Included only when a student's `progress_logs` contradict a milestone marked `done` (e.g., `ST002` `L057` vs `ST002-G1-M2`), preserving exact `sample_calls.json` parity for conflict-free roadmaps (`ST001`) while surfacing discrepancies.
2. **`message` on an empty roadmap in `get_roadmap`:** Returned alongside `goals: []` and `updated_at: null` for `ST015` (who joined `2026-12-14` and has no roadmap yet) so callers get an explicit explanation instead of a bare empty object or false error.
3. **Coach-only fields in session and progress responses:** `internal_note` and `mentor_id` (in `list_sessions`/`reschedule_session`) and `logged_by` (in `get_progress`) are returned to `coach` callers and stripped for `teen` and `parent` callers, matching `sample_calls.json` for families while keeping coach context intact.
4. **Extra `student_parents` count in `POST /reset`:** Includes the `student_parents` association table count alongside entity counts from `load_all()` for complete reset verification.
