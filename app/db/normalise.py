"""Pure field normalisation functions."""

from __future__ import annotations

import re
from datetime import date, datetime

from app.config import UTC

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SLASH_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def normalise_id(value: str) -> str:
    """Trim whitespace and uppercase an identifier."""
    cleaned = value.strip().upper()
    if not cleaned:
        raise ValueError("Identifier must not be empty")
    return cleaned


def _title_word(word: str) -> str:
    if "'" not in word:
        return word[:1].upper() + word[1:].lower()
    return "'".join(
        part[:1].upper() + part[1:].lower() if part else ""
        for part in word.split("'")
    )


def normalise_name(value: str) -> str:
    """Trim, collapse spaces, and title-case each word preserving apostrophes."""
    words = value.strip().split()
    if not words:
        raise ValueError("Name must not be empty")
    return " ".join(_title_word(word) for word in words)


def normalise_date(value: str | date) -> date:
    """Accept YYYY-MM-DD or day-first DD/MM/YYYY (used in L006, L023, L042) and return a date."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise TypeError(f"Expected date string, got {type(value).__name__}")
    cleaned = value.strip()
    if _ISO_DATE_RE.match(cleaned):
        return date.fromisoformat(cleaned)
    if _SLASH_DATE_RE.match(cleaned):
        return datetime.strptime(cleaned, "%d/%m/%Y").date()
    raise ValueError(f"Unsupported date format: {value!r}")


def normalise_datetime_utc(value: str | datetime) -> datetime:
    """Require an offset-aware ISO datetime and return naive UTC for SQLite sorting/comparison."""
    # SQLite drops tzinfo on DateTime columns; storing naive UTC normalises Z (S007/S008) and +05:30 uniformly.
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.strip())
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise TypeError(f"Expected datetime string, got {type(value).__name__}")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"Datetime must include timezone offset: {value!r}")
    return parsed.astimezone(UTC).replace(tzinfo=None)


def normalise_optional_text(value: str | None) -> str | None:
    """Convert empty or whitespace-only text to None; keep non-empty text (e.g. S010) verbatim."""
    if value is None or not value.strip():
        return None
    return value
