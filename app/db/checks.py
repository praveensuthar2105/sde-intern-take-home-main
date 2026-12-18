"""Shared generic consistency checks across roadmap milestones and progress logs."""

from __future__ import annotations

from dataclasses import dataclass

_PENDING_CUES: tuple[str, ...] = ("pending", "not submitted", "not done", "incomplete")


@dataclass(frozen=True)
class MilestoneConflict:
    """Contradiction between a recorded done milestone and a progress log."""

    milestone_id: str
    milestone_title: str
    log_id: str
    log_date: str
    detail: str


def find_milestone_conflicts(
    done_milestones: list[tuple[str, str]],
    logs: list[tuple[str, str, str]],
) -> list[MilestoneConflict]:
    """Flag logs reporting pending work on milestones marked done."""
    conflicts: list[MilestoneConflict] = []
    for log_id, log_date, text in logs:
        text_lower = text.lower()
        if not any(cue in text_lower for cue in _PENDING_CUES):
            continue
        for milestone_id, title in done_milestones:
            if title.lower() in text_lower:
                conflicts.append(
                    MilestoneConflict(
                        milestone_id=milestone_id,
                        milestone_title=title,
                        log_id=log_id,
                        log_date=log_date,
                        detail=(
                            f"Log {log_id} ({log_date}) reports pending work for "
                            f"done milestone {milestone_id} ({title})."
                        ),
                    )
                )
    return conflicts
