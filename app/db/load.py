"""Transactional SQLAlchemy ORM loader for canonical Alcovia JSON datasets."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.orm import sessionmaker

from app.config import DATA_DIR, REPORT_PATH, UTC, get_now
from app.db.checks import find_milestone_conflicts
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.models import (
    CoachRecord,
    FaqRecord,
    ParentRecord,
    ProgressLogRecord,
    RoadmapRecord,
    SessionRecord,
    StudentRecord,
)
from app.db.report import Conflict, LoadReport, Rejection, write_report
from app.db.tables import (
    Base,
    Coach,
    Faq,
    MilestoneStatus,
    Parent,
    ProgressLog,
    Roadmap,
    RoadmapGoal,
    RoadmapMilestone,
    Session,
    SessionStatus,
    Student,
    StudentParent,
)


@dataclass(frozen=True)
class _ValidatedData:
    coaches: list[CoachRecord]
    parents: list[ParentRecord]
    students: list[StudentRecord]
    roadmaps: list[RoadmapRecord]
    sessions: list[SessionRecord]
    progress_logs: list[ProgressLogRecord]
    faqs: list[FaqRecord]


def _read_json_list(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        raise ValueError(f"{path.name} must contain a JSON array of objects")
    return raw


def _validate_records[T: BaseModel](
    rows: list[dict[str, Any]],
    model: type[T],
    filename: str,
    id_key: str,
    rejections: list[Rejection],
) -> list[T]:
    valid: list[T] = []
    for idx, row in enumerate(rows):
        try:
            valid.append(model.model_validate(row))
        except ValidationError as exc:
            record_id = str(row.get(id_key, f"index:{idx}"))
            rejections.append(Rejection(file=filename, record_id=record_id, reason=str(exc)))
    return valid


def _deduplicate_sessions(
    sessions: list[SessionRecord],
    duplicates_removed: list[str],
    conflicts: list[Conflict],
) -> list[SessionRecord]:
    # REQ-3.6: deduplicate exact repeats like S057 (keep first) and flag any differing copy.
    seen: dict[str, SessionRecord] = {}
    unique: list[SessionRecord] = []
    for session in sessions:
        existing = seen.get(session.session_id)
        if existing is None:
            seen[session.session_id] = session
            unique.append(session)
            continue
        duplicates_removed.append(session.session_id)
        if existing != session:
            conflicts.append(
                Conflict(
                    kind="duplicate_session_differs",
                    record_id=session.session_id,
                    detail="Duplicate session_id has differing fields; kept first occurrence.",
                )
            )
    return unique


def _load_validated_data(data_dir: Path, report: LoadReport) -> _ValidatedData:
    rej = report.rejections
    coaches = _validate_records(_read_json_list(data_dir / "coaches.json"), CoachRecord, "coaches.json", "coach_id", rej)
    parents = _validate_records(_read_json_list(data_dir / "parents.json"), ParentRecord, "parents.json", "parent_id", rej)
    students = _validate_records(_read_json_list(data_dir / "students.json"), StudentRecord, "students.json", "student_id", rej)
    roadmaps = _validate_records(_read_json_list(data_dir / "roadmaps.json"), RoadmapRecord, "roadmaps.json", "student_id", rej)
    raw_sessions = _validate_records(_read_json_list(data_dir / "sessions.json"), SessionRecord, "sessions.json", "session_id", rej)
    sessions = _deduplicate_sessions(raw_sessions, report.duplicates_removed, report.conflicts)
    progress_logs = _validate_records(_read_json_list(data_dir / "progress_logs.json"), ProgressLogRecord, "progress_logs.json", "log_id", rej)
    faqs = _validate_records(_read_json_list(data_dir / "faqs.json"), FaqRecord, "faqs.json", "faq_id", rej)
    return _ValidatedData(coaches, parents, students, roadmaps, sessions, progress_logs, faqs)


def _check_coach_links(
    coaches: list[CoachRecord],
    students: list[StudentRecord],
    conflicts: list[Conflict],
) -> None:
    coach_map = {c.coach_id: c for c in coaches}
    student_map = {s.student_id: s for s in students}
    for student in students:
        coach = coach_map.get(student.coach_id)
        if coach is None:
            conflicts.append(Conflict("missing_coach", student.student_id, f"Unknown coach {student.coach_id}"))
        elif student.student_id not in coach.student_ids:
            conflicts.append(Conflict("coach_link_mismatch", student.student_id, f"Missing from {coach.coach_id}.student_ids"))
    for coach in coaches:
        for sid in coach.student_ids:
            linked = student_map.get(sid)
            if linked is None or linked.coach_id != coach.coach_id:
                conflicts.append(Conflict("coach_link_mismatch", coach.coach_id, f"Student {sid} does not point back"))


def _check_parent_links(
    parents: list[ParentRecord],
    students: list[StudentRecord],
    conflicts: list[Conflict],
) -> None:
    parent_map = {p.parent_id: p for p in parents}
    student_map = {s.student_id: s for s in students}
    for student in students:
        for pid in student.parent_ids:
            parent = parent_map.get(pid)
            if parent is None:
                conflicts.append(Conflict("missing_parent", student.student_id, f"Unknown parent {pid}"))
            elif student.student_id not in parent.student_ids:
                conflicts.append(Conflict("parent_link_mismatch", student.student_id, f"Missing from {pid}.student_ids"))
    for parent in parents:
        for sid in parent.student_ids:
            linked = student_map.get(sid)
            if linked is None or parent.parent_id not in linked.parent_ids:
                conflicts.append(Conflict("parent_link_mismatch", parent.parent_id, f"Student {sid} does not point back"))


def _check_progress_milestone_conflicts(
    roadmaps: list[RoadmapRecord],
    progress_logs: list[ProgressLogRecord],
    conflicts: list[Conflict],
) -> None:
    logs_by_student: dict[str, list[tuple[str, str, str]]] = {}
    for log in progress_logs:
        logs_by_student.setdefault(log.student_id, []).append(
            (log.log_id, log.date.isoformat(), log.text)
        )
    for rm in roadmaps:
        done_ms = [
            (ms.milestone_id, ms.title)
            for goal in rm.goals
            for ms in goal.milestones
            if ms.status == MilestoneStatus.DONE
        ]
        found = find_milestone_conflicts(done_ms, logs_by_student.get(rm.student_id, []))
        for item in found:
            conflicts.append(
                Conflict(
                    kind="progress_vs_milestone",
                    record_id=item.log_id,
                    detail=item.detail,
                )
            )


def _check_anomalies(now_naive_utc: datetime, data: _ValidatedData, report: LoadReport) -> None:
    # REQ-5.3.3 / S006: keep past-scheduled sessions as recorded; report them for visibility.
    for session in data.sessions:
        if session.status == SessionStatus.SCHEDULED and session.start < now_naive_utc:
            report.warnings.append(
                f"Past scheduled session kept as recorded: {session.session_id} ({session.start.isoformat()}Z)"
            )
    roadmap_students = {rm.student_id for rm in data.roadmaps}
    # ST015 joined recently and has no roadmap in roadmaps.json; warn without synthesizing rows.
    for student in data.students:
        if student.student_id not in roadmap_students:
            report.warnings.append(f"Student has no roadmap: {student.student_id}")
    _check_progress_milestone_conflicts(data.roadmaps, data.progress_logs, report.conflicts)


def _insert_entities(db: OrmSession, data: _ValidatedData) -> None:
    db.add_all([Coach(coach_id=c.coach_id, name=c.name, email=c.email) for c in data.coaches])
    db.flush()
    db.add_all([Parent(parent_id=p.parent_id, name=p.name, phone=p.phone, email=p.email) for p in data.parents])
    db.flush()
    db.add_all(
        [
            Student(
                student_id=s.student_id,
                name=s.name,
                grade=s.grade,
                coach_id=s.coach_id,
                status=s.status,
                joined_on=s.joined_on,
                phone=s.phone,
            )
            for s in data.students
        ]
    )
    db.flush()
    db.add_all(
        [StudentParent(student_id=s.student_id, parent_id=pid) for s in data.students for pid in s.parent_ids]
    )
    db.flush()


def _insert_roadmaps(db: OrmSession, roadmaps: list[RoadmapRecord]) -> None:
    db.add_all(
        [
            Roadmap(
                student_id=rm.student_id,
                updated_at=rm.updated_at,
                goals=[
                    RoadmapGoal(
                        goal_id=g.goal_id,
                        position=g_pos,
                        title=g.title,
                        milestones=[
                            RoadmapMilestone(
                                milestone_id=ms.milestone_id,
                                position=m_pos,
                                title=ms.title,
                                status=ms.status,
                                due_date=ms.due_date,
                            )
                            for m_pos, ms in enumerate(g.milestones)
                        ],
                    )
                    for g_pos, g in enumerate(rm.goals)
                ],
            )
            for rm in roadmaps
        ]
    )
    db.flush()


def _insert_sessions(db: OrmSession, sessions: list[SessionRecord]) -> None:
    db.add_all(
        [
            Session(
                session_id=s.session_id,
                student_id=s.student_id,
                mentor_id=s.mentor_id,
                mentor_name=s.mentor_name,
                type=s.type,
                start=s.start,
                duration_min=s.duration_min,
                status=s.status,
                internal_note=s.internal_note,
                summary_for_family=s.summary_for_family,
            )
            for s in sessions
        ]
    )
    db.flush()


def _insert_progress_logs(db: OrmSession, progress_logs: list[ProgressLogRecord]) -> None:
    db.add_all(
        [
            ProgressLog(
                log_id=p.log_id,
                student_id=p.student_id,
                date=p.date,
                text=p.text,
                logged_by=p.logged_by,
            )
            for p in progress_logs
        ]
    )
    db.flush()


def _insert_faqs(db: OrmSession, faqs: list[FaqRecord]) -> None:
    db.add_all(
        [
            Faq(
                faq_id=f.faq_id,
                question=f.question,
                answer=f.answer,
                category=f.category,
                updated_at=f.updated_at,
                audience=f.audience,
            )
            for f in faqs
        ]
    )
    db.flush()


def _fetch_counts(db: OrmSession) -> dict[str, int]:
    targets: tuple[tuple[str, type[Base]], ...] = (
        ("students", Student),
        ("parents", Parent),
        ("coaches", Coach),
        ("student_parents", StudentParent),
        ("roadmaps", Roadmap),
        ("roadmap_goals", RoadmapGoal),
        ("roadmap_milestones", RoadmapMilestone),
        ("sessions", Session),
        ("progress_logs", ProgressLog),
        ("faqs", Faq),
    )
    return {
        name: int(db.scalar(select(func.count()).select_from(model)) or 0)
        for name, model in targets
    }


def load_all(
    session_factory: sessionmaker[OrmSession],
    data_dir: Path = DATA_DIR,
) -> LoadReport:
    """Validate, normalise, and load canonical JSON datasets using SQLAlchemy ORM."""
    report = LoadReport()
    now_naive_utc = get_now(data_dir).astimezone(UTC).replace(tzinfo=None)
    data = _load_validated_data(data_dir, report)
    _check_coach_links(data.coaches, data.students, report.conflicts)
    _check_parent_links(data.parents, data.students, report.conflicts)
    _check_anomalies(now_naive_utc, data, report)

    with session_factory() as db, db.begin():
        conn = db.connection()
        Base.metadata.drop_all(bind=conn)
        Base.metadata.create_all(bind=conn)
        _insert_entities(db, data)
        _insert_roadmaps(db, data.roadmaps)
        _insert_sessions(db, data.sessions)
        _insert_progress_logs(db, data.progress_logs)
        _insert_faqs(db, data.faqs)
        report.counts = _fetch_counts(db)
    return report


def main() -> None:
    """Run the ORM loader against the project data directory and write the report."""
    session_factory = get_session_factory()
    try:
        report = load_all(session_factory, DATA_DIR)
        write_report(report, REPORT_PATH)
    finally:
        dispose_session_factory(session_factory)


if __name__ == "__main__":
    main()
