"""Pydantic v2 input models delegating normalisation to normalise.py."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from app.db.normalise import (
    normalise_date,
    normalise_datetime_utc,
    normalise_id,
    normalise_name,
    normalise_optional_text,
)
from app.db.tables import FaqAudience, MilestoneStatus, SessionStatus, StudentStatus


def _require_non_empty_text(value: str) -> str:
    if not value.strip():
        raise ValueError("Text field must not be empty")
    return value


def _require_trimmed_text(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Text field must not be empty")
    return cleaned


NormId = Annotated[str, BeforeValidator(normalise_id)]
NormName = Annotated[str, BeforeValidator(normalise_name)]
NormDate = Annotated[date, BeforeValidator(normalise_date)]
NormUtcDatetime = Annotated[datetime, BeforeValidator(normalise_datetime_utc)]
NormOptionalText = Annotated[str | None, BeforeValidator(normalise_optional_text)]
NonEmptyText = Annotated[str, BeforeValidator(_require_non_empty_text)]
TrimmedText = Annotated[str, BeforeValidator(_require_trimmed_text)]


class StrictModel(BaseModel):
    """Base model forbidding unexpected fields."""

    model_config = ConfigDict(extra="forbid")


class CoachRecord(StrictModel):
    coach_id: NormId
    name: NormName
    email: TrimmedText
    student_ids: list[NormId]


class ParentRecord(StrictModel):
    parent_id: NormId
    name: NormName
    phone: TrimmedText
    email: TrimmedText
    student_ids: list[NormId]


class StudentRecord(StrictModel):
    student_id: NormId
    name: NormName
    grade: int = Field(ge=1, le=12)
    coach_id: NormId
    parent_ids: list[NormId]
    status: StudentStatus
    joined_on: NormDate
    phone: TrimmedText


class MilestoneRecord(StrictModel):
    milestone_id: NormId
    title: TrimmedText
    status: MilestoneStatus
    due_date: NormDate


class GoalRecord(StrictModel):
    goal_id: NormId
    title: TrimmedText
    milestones: list[MilestoneRecord]


class RoadmapRecord(StrictModel):
    student_id: NormId
    updated_at: NormDate
    goals: list[GoalRecord]


class SessionRecord(StrictModel):
    session_id: NormId
    student_id: NormId
    mentor_id: NormId
    mentor_name: NormName
    type: TrimmedText
    start: NormUtcDatetime
    duration_min: int = Field(gt=0)
    status: SessionStatus
    internal_note: NormOptionalText
    summary_for_family: NormOptionalText


class ProgressLogRecord(StrictModel):
    log_id: NormId
    student_id: NormId
    date: NormDate
    text: NonEmptyText
    logged_by: NormId


class FaqRecord(StrictModel):
    faq_id: NormId
    question: TrimmedText
    answer: TrimmedText
    category: TrimmedText
    updated_at: NormDate
    audience: FaqAudience
