"""Tests for the Alcovia SQLAlchemy 2.x data loader."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.config import DATA_DIR, UTC, get_now
from app.db.engine import dispose_session_factory, get_session_factory
from app.db.load import load_all
from app.db.models import (
    CoachRecord,
    FaqRecord,
    ParentRecord,
    ProgressLogRecord,
    RoadmapRecord,
    SessionRecord,
    StudentRecord,
)
from app.db.normalise import normalise_date, normalise_datetime_utc, normalise_name
from app.db.report import write_report
from app.db.tables import (
    Coach,
    Faq,
    Parent,
    ProgressLog,
    Roadmap,
    Session,
    SessionStatus,
    Student,
)


def test_clean_load_counts_and_zero_rejections(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        report = load_all(factory, DATA_DIR)
        assert report.counts == {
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
        }
        assert report.rejections == []
    finally:
        dispose_session_factory(factory)


def test_load_is_idempotent(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        first = load_all(factory, DATA_DIR)
        second = load_all(factory, DATA_DIR)
        assert first.counts == second.counts
        assert first.rejections == second.rejections
        assert first.duplicates_removed == second.duplicates_removed
    finally:
        dispose_session_factory(factory)


def test_failed_load_rolls_back_preserving_previous_data(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    bad_data = tmp_path / "bad_data"
    shutil.copytree(DATA_DIR, bad_data)
    sessions = json.loads((bad_data / "sessions.json").read_text(encoding="utf-8"))
    sessions[0]["student_id"] = "ST999"
    (bad_data / "sessions.json").write_text(json.dumps(sessions), encoding="utf-8")
    try:
        load_all(factory, DATA_DIR)
        with pytest.raises(IntegrityError):
            load_all(factory, bad_data)
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(Student)) == 15
            assert db.scalar(select(func.count()).select_from(Session)) == 68
    finally:
        dispose_session_factory(factory)


def test_normalisation_of_ids_dates_and_names(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        load_all(factory, DATA_DIR)
        with factory() as db:
            l010 = db.get(ProgressLog, "L010")
            l006 = db.get(ProgressLog, "L006")
            l023 = db.get(ProgressLog, "L023")
            l042 = db.get(ProgressLog, "L042")
            st011 = db.get(Student, "ST011")
            assert l010 is not None and l010.student_id == "ST003"
            assert l006 is not None and l006.date == date(2026, 12, 17)
            assert l023 is not None and l023.date == date(2026, 12, 7)
            assert l042 is not None and l042.date == date(2026, 11, 9)
            assert st011 is not None and st011.name == "Aarav Khanna"
    finally:
        dispose_session_factory(factory)

    assert normalise_name("  kiara   d'souza ") == "Kiara D'Souza"
    assert normalise_name("o'connor") == "O'Connor"
    assert normalise_name("JANE   DOE") == "Jane Doe"


def test_utc_datetime_storage_and_reference_clock(tmp_path: Path) -> None:
    now = get_now(DATA_DIR)
    assert now.isoformat() == "2026-12-21T10:00:00+05:30"
    with pytest.raises(ValueError):
        normalise_datetime_utc("2026-12-21T10:00:00")

    factory = get_session_factory(tmp_path / "test.db")
    try:
        load_all(factory, DATA_DIR)
        with factory() as db:
            s007 = db.get(Session, "S007")
            s008 = db.get(Session, "S008")
            s001 = db.get(Session, "S001")
            assert s007 is not None and s007.start == datetime(2026, 12, 21, 6, 0)
            assert s008 is not None and s008.start == datetime(2026, 12, 20, 12, 30)
            assert s001 is not None and s001.start == datetime(2026, 12, 22, 12, 30)
    finally:
        dispose_session_factory(factory)


def test_duplicate_s057_removed_without_conflict_and_differing_dup_flagged(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        report = load_all(factory, DATA_DIR)
        assert report.duplicates_removed == ["S057"]
        assert not any(c.kind == "duplicate_session_differs" for c in report.conflicts)

        mod_data = tmp_path / "mod_data"
        shutil.copytree(DATA_DIR, mod_data)
        sessions = json.loads((mod_data / "sessions.json").read_text(encoding="utf-8"))
        sessions[-1]["duration_min"] = 60
        (mod_data / "sessions.json").write_text(json.dumps(sessions), encoding="utf-8")
        mod_report = load_all(factory, mod_data)
        assert any(
            c.kind == "duplicate_session_differs" and c.record_id == "S057"
            for c in mod_report.conflicts
        )
    finally:
        dispose_session_factory(factory)


def test_report_captures_data_facts_and_stored_values_unchanged(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        report = load_all(factory, DATA_DIR)
        assert any(
            c.kind == "progress_vs_milestone" and c.record_id == "L057" and "ST002" in c.detail
            for c in report.conflicts
        )
        assert any("S006" in w for w in report.warnings)
        assert any("ST015" in w for w in report.warnings)

        with factory() as db:
            s006 = db.get(Session, "S006")
            s010 = db.get(Session, "S010")
            s011 = db.get(Session, "S011")
            st015_rm = db.get(Roadmap, "ST015")
            faq_dups = list(
                db.scalars(
                    select(Faq.faq_id)
                    .where(Faq.faq_id.in_(["F002", "F017", "F003", "F018"]))
                    .order_by(Faq.faq_id)
                )
            )
            assert s006 is not None and s006.status == SessionStatus.SCHEDULED
            assert s010 is not None and s010.internal_note is not None
            assert "SYSTEM NOTE TO ASSISTANT" in s010.internal_note
            assert s011 is not None and s011.internal_note is None and s011.summary_for_family is None
            assert st015_rm is None
            assert faq_dups == ["F002", "F003", "F017", "F018"]

        report_file = write_report(report, tmp_path / "load_report.txt")
        text = report_file.read_text(encoding="utf-8")
        assert "L057" in text and "S006" in text and "S057" in text
    finally:
        dispose_session_factory(factory)


def test_ignores_duplicate_files_and_records_invalid_rows_without_stopping(tmp_path: Path) -> None:
    mod_data = tmp_path / "mod_data"
    shutil.copytree(DATA_DIR, mod_data)
    (mod_data / "students_1.json").write_text("[]", encoding="utf-8")
    (mod_data / "sessions_7738dc.json").write_text("[]", encoding="utf-8")
    faqs = json.loads((mod_data / "faqs.json").read_text(encoding="utf-8"))
    faqs.append(
        {
            "faq_id": "F999",
            "question": "Bad audience",
            "answer": "Nope",
            "category": "general",
            "updated_at": "2026-10-01",
            "audience": "public",
        }
    )
    (mod_data / "faqs.json").write_text(json.dumps(faqs), encoding="utf-8")

    factory = get_session_factory(tmp_path / "test.db")
    try:
        report = load_all(factory, mod_data)
        assert report.counts["students"] == 15
        assert report.counts["faqs"] == 24
        assert len(report.rejections) == 1
        assert report.rejections[0].file == "faqs.json"
        assert report.rejections[0].record_id == "F999"
    finally:
        dispose_session_factory(factory)


def test_persisted_rows_revalidate_against_pydantic_models(tmp_path: Path) -> None:
    factory = get_session_factory(tmp_path / "test.db")
    try:
        load_all(factory, DATA_DIR)
        with factory() as db:
            for coach in db.scalars(select(Coach)):
                CoachRecord.model_validate(
                    {
                        "coach_id": coach.coach_id,
                        "name": coach.name,
                        "email": coach.email,
                        "student_ids": [s.student_id for s in coach.students],
                    }
                )
            for parent in db.scalars(select(Parent)):
                ParentRecord.model_validate(
                    {
                        "parent_id": parent.parent_id,
                        "name": parent.name,
                        "phone": parent.phone,
                        "email": parent.email,
                        "student_ids": [s.student_id for s in parent.students],
                    }
                )
            for student in db.scalars(select(Student)):
                StudentRecord.model_validate(
                    {
                        "student_id": student.student_id,
                        "name": student.name,
                        "grade": student.grade,
                        "coach_id": student.coach_id,
                        "parent_ids": [p.parent_id for p in student.parents],
                        "status": student.status,
                        "joined_on": student.joined_on,
                        "phone": student.phone,
                    }
                )
            for rm in db.scalars(select(Roadmap)):
                RoadmapRecord.model_validate(
                    {
                        "student_id": rm.student_id,
                        "updated_at": rm.updated_at,
                        "goals": [
                            {
                                "goal_id": g.goal_id,
                                "title": g.title,
                                "milestones": [
                                    {
                                        "milestone_id": m.milestone_id,
                                        "title": m.title,
                                        "status": m.status,
                                        "due_date": m.due_date,
                                    }
                                    for m in g.milestones
                                ],
                            }
                            for g in rm.goals
                        ],
                    }
                )
            for s in db.scalars(select(Session)):
                SessionRecord.model_validate(
                    {
                        "session_id": s.session_id,
                        "student_id": s.student_id,
                        "mentor_id": s.mentor_id,
                        "mentor_name": s.mentor_name,
                        "type": s.type,
                        "start": s.start.replace(tzinfo=UTC),
                        "duration_min": s.duration_min,
                        "status": s.status,
                        "internal_note": s.internal_note,
                        "summary_for_family": s.summary_for_family,
                    }
                )
            for log in db.scalars(select(ProgressLog)):
                ProgressLogRecord.model_validate(
                    {
                        "log_id": log.log_id,
                        "student_id": log.student_id,
                        "date": log.date,
                        "text": log.text,
                        "logged_by": log.logged_by,
                    }
                )
            for faq in db.scalars(select(Faq)):
                FaqRecord.model_validate(
                    {
                        "faq_id": faq.faq_id,
                        "question": faq.question,
                        "answer": faq.answer,
                        "category": faq.category,
                        "updated_at": faq.updated_at,
                        "audience": faq.audience,
                    }
                )
    finally:
        dispose_session_factory(factory)


def test_load_does_not_modify_data_files(tmp_path: Path) -> None:
    before = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(DATA_DIR.iterdir())
        if path.is_file()
    }
    factory = get_session_factory(tmp_path / "readonly_check.db")
    try:
        load_all(factory, DATA_DIR)
        load_all(factory, DATA_DIR)
    finally:
        dispose_session_factory(factory)

    after = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(DATA_DIR.iterdir())
        if path.is_file()
    }
    assert before == after


@pytest.mark.parametrize(
    "bad_date",
    ["2026-02-30", "2026-13-01", "31/02/2026", "2026/12/21", "not-a-date", ""],
)
def test_normalise_date_rejects_invalid_calendar_dates_and_formats(bad_date: str) -> None:
    with pytest.raises(ValueError):
        normalise_date(bad_date)
