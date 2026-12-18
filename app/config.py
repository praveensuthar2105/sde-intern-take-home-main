"""Project paths, port settings, policy constants, and reference clock."""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
DATA_DIR: Path = PROJECT_ROOT / "data"
BUILD_DIR: Path = PROJECT_ROOT / "build"
DB_PATH: Path = BUILD_DIR / "alcovia.db"
REPORT_PATH: Path = BUILD_DIR / "load_report.txt"
ACTIONS_LOG_PATH: Path = PROJECT_ROOT / "actions_log.jsonl"
IST: ZoneInfo = ZoneInfo("Asia/Kolkata")
UTC: ZoneInfo = ZoneInfo("UTC")

# REQ-5.6 / F017: 12h notice measured from original session start; F016/S068: break is inclusive.
RESCHEDULE_NOTICE_HOURS: int = 12
MONTHLY_RESCHEDULE_CAP: int = 3
WINTER_BREAK_START: date = date(2026, 12, 30)
WINTER_BREAK_END: date = date(2027, 1, 3)


def format_ist(dt: datetime) -> str:
    """Format a naive-UTC or timezone-aware datetime as an IST (+05:30) ISO string."""
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt
    return aware.astimezone(IST).isoformat(timespec="seconds")


def get_port() -> int:
    """Return the HTTP listen port from PORT env var, defaulting to 8000."""
    return int(os.environ.get("PORT", "8000"))


def get_now(data_dir: Path = DATA_DIR) -> datetime:
    """Read the authoritative current time from meta.json instead of the system clock."""
    meta_path = data_dir / "meta.json"
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    now_raw = payload.get("now")
    if not isinstance(now_raw, str):
        raise TypeError("meta.json 'now' must be an ISO-8601 string")
    parsed = datetime.fromisoformat(now_raw.strip())
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("meta.json 'now' must include a timezone offset")
    return parsed
