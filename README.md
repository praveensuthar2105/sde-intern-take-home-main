# Alcovia AI Assistant Tool Layer

HTTP tool-layer service exposing eight tools (`POST /tools/<name>`), tool discovery (`GET /tools`), and reset (`POST /reset`) backed by SQLite (SQLAlchemy 2.x declarative models), Pydantic v2, and FastAPI. Targets Python 3.12+ (tested on Python `3.13.5` in `.venv`).

## Setup & Run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --workers 1 --port 8000
```

Base URL: `http://127.0.0.1:8000` (pass `--port <port>` to change the port, or run `.\.venv\Scripts\python.exe -m app.main` to honour the `PORT` env var; pass `--app-dir <repo_root>` when launching Uvicorn from another directory such as `app/` or the parent folder). Startup seeds SQLite automatically via FastAPI lifespan.

## Tests & Static Checks

Install dev dependencies with `.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt`, then run:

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
- **Reschedule rules:** `12h` notice is measured from the original session start (`S007` refused); the monthly cap of `3` per student per IST calendar month is shared across teen, parent, and coach callers and counted by the action timestamp in `actions_log.jsonl` (not target session date); `new_datetime` missing an offset returns `422 needs_clarification`, while malformed datetimes (e.g. `"not a date"`) return `400 invalid_request`.
- **Paused students (`ST013`):** Reads (`list_students`, `get_roadmap`, `list_sessions`, `get_progress`), `escalate_to_coach`, and `log_feedback` are allowed; `reschedule_session` is refused (`400 invalid_request`).
- **Teen escalations & parent feedback:** `escalate_to_coach` and `log_feedback` are permitted for any in-scope caller—teens may escalate for themselves despite family-oriented wording, linked parents may log feedback for their child, and assigned coaches may invoke both for assigned students (`403 forbidden` out of scope).
- **Verbatim feedback logging:** `log_feedback` stores and logs raw text verbatim (including `<script>`/HTML payloads). This JSON service never renders HTML; any UI displaying `actions_log.jsonl` must escape text on output.
- **Coach fields (`list_sessions`, `reschedule_session`, `get_progress`):** Coach callers receive `mentor_id` and `internal_note` on session responses (including `reschedule_session`) and `logged_by` on `get_progress`; parent and teen callers never receive these fields.
- **FAQ search & deduplication (`REQ-5.5.3`):** Repeated questions (`F002`/`F017`, `F003`/`F018`) return only the newest `updated_at` entry (`F017`, `F018`). Multi-term queries require every non-stopword term to match (`"retention discount"` returns `[]` to teens/parents rather than guessing sibling discount `F015`).
- **Persistence, IDs & concurrency:** `escalate_to_coach` and `log_feedback` persist rows in SQLite (`escalations` and `feedback` tables generating sequential `T-XXXX`/`FB-XXXX` IDs cleared by `POST /reset`) and append one JSON line per successful action to `actions_log.jsonl`. The service uses a single worker (`--workers 1`) and a process-level `threading.RLock`.
- **Request dates vs data ingestion & access:** Legacy `DD/MM/YYYY` dates in source JSON (`L006`, `L023`, `L042`) are parsed day-first on load, whereas `get_progress` API request bounds (`from`/`to`) strictly require ISO `YYYY-MM-DD` (`12/12/2026` returns `400 invalid_request`). Known callers get `403 forbidden` for out-of-scope targets and `404 not_found` for nonexistent targets without leaking names or batch hints; access checks run before argument validation.

## Documented Deviations from `sample_calls.json`

1. **`conflicts` key in `get_roadmap`:** Included only when a student's `progress_logs` contradict a milestone marked `done` (e.g., `ST002` `L057` vs `ST002-G1-M2`), preserving exact `sample_calls.json` parity for conflict-free roadmaps (`ST001`) while surfacing discrepancies.
2. **`message` on an empty roadmap in `get_roadmap`:** Returned alongside `goals: []` and `updated_at: null` for `ST015` (who joined `2026-12-14` and has no roadmap yet) so callers get an explicit explanation instead of a bare empty object or false error.
3. **Coach-only fields in session and progress responses:** `internal_note` and `mentor_id` (in `list_sessions`/`reschedule_session`) and `logged_by` (in `get_progress`) are returned to `coach` callers and stripped for `teen` and `parent` callers, matching `sample_calls.json` for families while keeping coach context intact.
4. **Extra `student_parents` count in `POST /reset`:** Includes the `student_parents` association table count alongside entity counts from `load_all()` for complete reset verification.
