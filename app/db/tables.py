"""SQLAlchemy 2.x declarative models and status enums."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class StudentStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"


class MilestoneStatus(StrEnum):
    DONE = "done"
    IN_PROGRESS = "in_progress"
    NOT_STARTED = "not_started"


class SessionStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class FaqAudience(StrEnum):
    ALL = "all"
    INTERNAL = "internal"


def _enum_col[E: StrEnum](enum_cls: type[E], name: str) -> Enum:
    return Enum(
        enum_cls,
        native_enum=False,
        create_constraint=True,
        values_callable=lambda obj: [member.value for member in obj],
        name=name,
    )


class Base(DeclarativeBase):
    """Declarative base for all Alcovia SQLite tables."""


class StudentParent(Base):
    __tablename__ = "student_parents"

    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), primary_key=True
    )
    parent_id: Mapped[str] = mapped_column(
        String, ForeignKey("parents.parent_id"), primary_key=True
    )


class Coach(Base):
    __tablename__ = "coaches"

    coach_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)

    students: Mapped[list[Student]] = relationship(back_populates="coach")
    progress_logs: Mapped[list[ProgressLog]] = relationship(back_populates="coach")


class Parent(Base):
    __tablename__ = "parents"

    parent_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    phone: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)

    students: Mapped[list[Student]] = relationship(
        secondary="student_parents",
        back_populates="parents",
        viewonly=True,
    )


class Student(Base):
    __tablename__ = "students"
    __table_args__ = (
        CheckConstraint("grade >= 1 AND grade <= 12", name="ck_students_grade"),
    )

    student_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    grade: Mapped[int] = mapped_column(Integer, nullable=False)
    coach_id: Mapped[str] = mapped_column(
        String, ForeignKey("coaches.coach_id"), nullable=False
    )
    status: Mapped[StudentStatus] = mapped_column(
        _enum_col(StudentStatus, "ck_students_status"), nullable=False
    )
    joined_on: Mapped[date] = mapped_column(Date, nullable=False)
    phone: Mapped[str] = mapped_column(String, nullable=False)

    coach: Mapped[Coach] = relationship(back_populates="students")
    parents: Mapped[list[Parent]] = relationship(
        secondary="student_parents",
        back_populates="students",
        viewonly=True,
    )
    roadmap: Mapped[Roadmap | None] = relationship(
        back_populates="student", uselist=False
    )
    sessions: Mapped[list[Session]] = relationship(back_populates="student")
    progress_logs: Mapped[list[ProgressLog]] = relationship(back_populates="student")


class Roadmap(Base):
    __tablename__ = "roadmaps"

    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), primary_key=True
    )
    updated_at: Mapped[date] = mapped_column(Date, nullable=False)

    student: Mapped[Student] = relationship(back_populates="roadmap")
    goals: Mapped[list[RoadmapGoal]] = relationship(
        back_populates="roadmap",
        order_by="RoadmapGoal.position",
    )


class RoadmapGoal(Base):
    __tablename__ = "roadmap_goals"

    goal_id: Mapped[str] = mapped_column(String, primary_key=True)
    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("roadmaps.student_id"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)

    roadmap: Mapped[Roadmap] = relationship(back_populates="goals")
    milestones: Mapped[list[RoadmapMilestone]] = relationship(
        back_populates="goal",
        order_by="RoadmapMilestone.position",
    )


class RoadmapMilestone(Base):
    __tablename__ = "roadmap_milestones"

    milestone_id: Mapped[str] = mapped_column(String, primary_key=True)
    goal_id: Mapped[str] = mapped_column(
        String, ForeignKey("roadmap_goals.goal_id"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[MilestoneStatus] = mapped_column(
        _enum_col(MilestoneStatus, "ck_milestones_status"), nullable=False
    )
    due_date: Mapped[date] = mapped_column(Date, nullable=False)

    goal: Mapped[RoadmapGoal] = relationship(back_populates="milestones")


class Session(Base):
    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("duration_min > 0", name="ck_sessions_duration"),
    )

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), nullable=False
    )
    mentor_id: Mapped[str] = mapped_column(String, nullable=False)
    mentor_name: Mapped[str] = mapped_column(String, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    start: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[SessionStatus] = mapped_column(
        _enum_col(SessionStatus, "ck_sessions_status"), nullable=False
    )
    internal_note: Mapped[str | None] = mapped_column(String, nullable=True)
    summary_for_family: Mapped[str | None] = mapped_column(String, nullable=True)

    student: Mapped[Student] = relationship(back_populates="sessions")


class ProgressLog(Base):
    __tablename__ = "progress_logs"

    log_id: Mapped[str] = mapped_column(String, primary_key=True)
    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    text: Mapped[str] = mapped_column(String, nullable=False)
    logged_by: Mapped[str] = mapped_column(
        String, ForeignKey("coaches.coach_id"), nullable=False
    )

    student: Mapped[Student] = relationship(back_populates="progress_logs")
    coach: Mapped[Coach] = relationship(back_populates="progress_logs")


class Faq(Base):
    __tablename__ = "faqs"

    faq_id: Mapped[str] = mapped_column(String, primary_key=True)
    question: Mapped[str] = mapped_column(String, nullable=False)
    answer: Mapped[str] = mapped_column(String, nullable=False)
    category: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[date] = mapped_column(Date, nullable=False)
    audience: Mapped[FaqAudience] = mapped_column(
        _enum_col(FaqAudience, "ck_faqs_audience"), nullable=False
    )


class Escalation(Base):
    __tablename__ = "escalations"

    task_id: Mapped[str] = mapped_column(String, primary_key=True)
    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), nullable=False
    )
    coach_id: Mapped[str] = mapped_column(
        String, ForeignKey("coaches.coach_id"), nullable=False
    )
    caller_id: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    summary: Mapped[str] = mapped_column(String, nullable=False)
    created_at_ist: Mapped[str] = mapped_column(String, nullable=False)


class Feedback(Base):
    __tablename__ = "feedback"

    feedback_id: Mapped[str] = mapped_column(String, primary_key=True)
    student_id: Mapped[str] = mapped_column(
        String, ForeignKey("students.student_id"), nullable=False
    )
    caller_id: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(String, nullable=False)
    created_at_ist: Mapped[str] = mapped_column(String, nullable=False)
