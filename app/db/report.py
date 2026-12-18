"""Load report dataclasses and plain-text writer."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.config import REPORT_PATH


@dataclass(frozen=True)
class Rejection:
    """Single invalid input record excluded from database insertion."""

    file: str
    record_id: str
    reason: str


@dataclass(frozen=True)
class Conflict:
    """Cross-file mismatch, differing duplicate, or content contradiction."""

    kind: str
    record_id: str
    detail: str


@dataclass
class LoadReport:
    """Summary of a full SQLite load run."""

    counts: dict[str, int] = field(default_factory=dict)
    rejections: list[Rejection] = field(default_factory=list)
    conflicts: list[Conflict] = field(default_factory=list)
    duplicates_removed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def format_report(report: LoadReport) -> str:
    """Render a LoadReport as plain text."""
    lines: list[str] = ["Alcovia SQLite Load Report", "=" * 26, "", "Table Counts:"]
    for table, count in report.counts.items():
        lines.append(f"  {table}: {count}")
    lines.extend(["", f"Rejections ({len(report.rejections)}):"])
    for rej in report.rejections:
        lines.append(f"  [{rej.file}] {rej.record_id}: {rej.reason}")
    lines.extend(["", f"Duplicates Removed ({len(report.duplicates_removed)}):"])
    for dup_id in report.duplicates_removed:
        lines.append(f"  {dup_id}")
    lines.extend(["", f"Conflicts ({len(report.conflicts)}):"])
    for conflict in report.conflicts:
        lines.append(f"  [{conflict.kind}] {conflict.record_id}: {conflict.detail}")
    lines.extend(["", f"Warnings ({len(report.warnings)}):"])
    for warning in report.warnings:
        lines.append(f"  {warning}")
    return "\n".join(lines) + "\n"


def write_report(report: LoadReport, path: Path = REPORT_PATH) -> Path:
    """Write the formatted LoadReport to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_report(report), encoding="utf-8")
    return path
