from datetime import date, time

import pytest
from helpers import PASSWORD, login

from app import create_app
from backend.models import Course, Examination, ExaminationSlot, User
from backend.models import db as _db
from config import TestConfig


@pytest.fixture
def app():
    return create_app(TestConfig)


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


# Users are created in short app contexts rather than with the `db` fixture,
# because a request reuses an already-pushed app context, which would let
# Flask-Login's cached user leak between requests.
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
    create_user("admin@example.com", role="admin")
    create_user("examiner@example.com", role="examiner", approval_status="approved")
    create_user("student@example.com", role="student")
    return {
        "admin": "admin@example.com",
        "examiner": "examiner@example.com",
        "student": "student@example.com",
    }


@pytest.fixture
def admin_client(client, users):
    login(client, users["admin"])
    return client
