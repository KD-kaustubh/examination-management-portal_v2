from datetime import date, time, timedelta

import pytest
from helpers import PASSWORD, hours_from_now, login

from app import create_app
from backend.models import (
    Booking,
    Course,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
)
from backend.models import db as _db
from backend.utils import now_local
from config import TestConfig


@pytest.fixture
def app(monkeypatch, tmp_path):
    # The broker circuit breaker is module state; start every test with it closed.
    monkeypatch.setattr("backend.tasks._broker_down_until", 0.0)
    app = create_app(TestConfig)
    # Exports and reports are written under the instance folder; keep them out of the project.
    app.instance_path = str(tmp_path)
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db(app):
    # TestConfig uses an in-memory SQLite database, fresh for every test.
    with app.app_context():
        yield _db
        _db.session.rollback()


@pytest.fixture
def outbox(app):
    """Emails "sent" during the test (MAIL_SUPPRESS_SEND records them)."""
    return app.extensions.setdefault("outbox", [])


# Model-level fixtures (used inside the `db` app context).


@pytest.fixture
def examiner(db):
    user = User(name="Exa Miner", email="examiner@example.com", password="secret-pass", role="examiner")
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def student(db):
    user = User(name="Stu Dent", email="student@example.com", password="secret-pass", role="student")
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture
def exam(db):
    course = Course(code="mad1", name="Modern Application Development I")
    examination = Examination(
        course=course, name="Viva 1", exam_type="viva", duration_minutes=30, maximum_marks=100
    )
    db.session.add(examination)
    db.session.commit()
    return examination


@pytest.fixture
def make_slot(db, exam, examiner):
    def _make(examination=None, capacity=2):
        slot = ExaminationSlot(
            examination=examination or exam,
            examiner=examiner,
            exam_date=date(2026, 11, 1),
            start_time=time(10, 0),
            end_time=time(10, 30),
            capacity=capacity,
        )
        db.session.add(slot)
        db.session.commit()
        return slot

    return _make


# API-level fixtures. Data is created in short app contexts, then requests run
# through the test client like a browser would.


@pytest.fixture
def create_user(app):
    def _create(email, role="student", **fields):
        with app.app_context():
            user = User(name=fields.pop("name", "Test User"), email=email, password=PASSWORD, role=role, **fields)
            _db.session.add(user)
            _db.session.commit()
            return user.id

    return _create


@pytest.fixture
def users(create_user):
    return {
        "admin": create_user("admin@example.com", role="admin", name="Admin"),
        "examiner": create_user("examiner@example.com", role="examiner", name="Exa Miner"),
        "examiner2": create_user("examiner2@example.com", role="examiner", name="Second Examiner"),
        "student": create_user("student@example.com", role="student", name="Stu Dent"),
        "student2": create_user("student2@example.com", role="student", name="Other Student"),
    }


@pytest.fixture
def admin_h(client, users):
    return login(client, "admin@example.com")


@pytest.fixture
def examiner_h(client, users):
    return login(client, "examiner@example.com")


@pytest.fixture
def examiner2_h(client, users):
    return login(client, "examiner2@example.com")


@pytest.fixture
def student_h(client, users):
    return login(client, "student@example.com")


@pytest.fixture
def student2_h(client, users):
    return login(client, "student2@example.com")


STAGE_WINDOWS = {
    # status: (slot window hours, booking window hours) relative to now
    "draft": ((24, 48), (49, 96)),
    "slot_creation": ((-1, 24), (25, 72)),
    "booking_open": ((-72, -25), (-1, 48)),
    "closed": ((-200, -150), (-100, -2)),
}


@pytest.fixture
def setup_exam(app, users):
    """Create an examination at a given stage, with a 100% rubric and both examiners assigned.

    Returns a dict of ids: exam, course, criteria, and any slots created with
    `slots=[(examiner_key, day_offset, "HH:MM", capacity), ...]` (local dates).
    """

    def _setup(status="booking_open", slots=(), rubric=True, maximum_marks=100, duration=30):
        (s1, s2), (b1, b2) = STAGE_WINDOWS[status]
        with app.app_context():
            course = Course(code=f"C{Course.query.count() + 1}", name="Course")
            exam = Examination(
                course=course, name="Viva", exam_type="viva", duration_minutes=duration,
                maximum_marks=maximum_marks, status=status, instructions="Bring your ID.",
                slot_creation_start=hours_from_now(s1), slot_creation_end=hours_from_now(s2),
                booking_start=hours_from_now(b1), booking_end=hours_from_now(b2),
            )
            _db.session.add(exam)
            criteria = []
            if rubric:
                criteria = [
                    RubricCriterion(examination=exam, criterion_name="Concepts", maximum_marks=10, weightage=60),
                    RubricCriterion(examination=exam, criterion_name="Communication", maximum_marks=5, weightage=40),
                ]
                _db.session.add_all(criteria)
            for key in ("examiner", "examiner2"):
                _db.session.add(ExaminerAssignment(examination=exam, examiner_id=users[key]))
            slot_objs = []
            today = now_local().date()
            for examiner_key, day_offset, start, capacity in slots:
                h, m = (int(x) for x in start.split(":"))
                begin = time(h, m)
                end_minutes = h * 60 + m + max(duration, 30)
                slot = ExaminationSlot(
                    examination=exam, examiner_id=users[examiner_key], exam_date=today + timedelta(days=day_offset),
                    start_time=begin, end_time=time(end_minutes // 60, end_minutes % 60), capacity=capacity,
                )
                _db.session.add(slot)
                slot_objs.append(slot)
            _db.session.commit()
            return {
                "exam": exam.id,
                "course": course.id,
                "criteria": [c.id for c in criteria],
                "slots": [s.id for s in slot_objs],
            }

    return _setup


@pytest.fixture
def book(app, users):
    """Insert a booking directly (bypassing the booking window)."""

    def _book(slot_id, student_key="student", status="booked"):
        with app.app_context():
            slot = _db.session.get(ExaminationSlot, slot_id)
            booking = Booking(student_id=users[student_key], slot=slot, status=status)
            _db.session.add(booking)
            _db.session.flush()
            slot.refresh_status()
            _db.session.commit()
            return booking.id

    return _book
