"""Regression tests: students must not get stuck with an examiner who cannot evaluate them.

Covers two safeguards:
- Slots are only listed and bookable while their examiner is approved and active.
- An examiner with non-cancelled bookings cannot be rejected.

The app's clock is pinned to 12:00 IST on 10 Jan 2030 with the booking window open.
"""

from datetime import date, datetime, time

import pytest
from helpers import csrf_token, login

from backend.models import (
    Booking,
    Course,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationSlot,
    RubricCriterion,
    User,
    db,
)

FIXED_UTC = datetime(2030, 1, 10, 6, 30)  # 12:00 IST


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: FIXED_UTC)


@pytest.fixture
def world(app, users, create_user):
    """An open exam with one slot for each of two approved examiners."""
    second = create_user("second@example.com", role="examiner", name="Second Examiner", approval_status="approved")
    with app.app_context():
        first = User.query.filter_by(email=users["examiner"]).one()
        exam = Examination(
            course=Course(code="MAD1", name="Modern Application Development I"),
            name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50,
            booking_start=datetime(2030, 1, 1), booking_end=datetime(2030, 1, 20),
        )
        db.session.add(exam)
        db.session.flush()
        slots = {
            "first": ExaminationSlot(examination_id=exam.id, examiner_id=first.id, exam_date=date(2030, 1, 15),
                                     start_time=time(10, 0), end_time=time(10, 30), capacity=3),
            "second": ExaminationSlot(examination_id=exam.id, examiner_id=second, exam_date=date(2030, 1, 16),
                                      start_time=time(14, 0), end_time=time(14, 30), capacity=3),
        }
        db.session.add_all(slots.values())
        db.session.commit()
        return {
            "exam": exam.id,
            "examiners": {"first": first.id, "second": second},
            "slots": {key: slot.id for key, slot in slots.items()},
            "student": User.query.filter_by(email=users["student"]).one().id,
        }


def set_examiner(app, examiner_id, **fields):
    with app.app_context():
        user = db.session.get(User, examiner_id)
        for key, value in fields.items():
            setattr(user, key, value)
        db.session.commit()


def add_booking(app, create_user, slot_id, email, status="booked"):
    student_id = create_user(email)
    with app.app_context():
        booking = Booking(student_id=student_id, slot=db.session.get(ExaminationSlot, slot_id))
        db.session.add(booking)
        if status == "cancelled":
            booking.cancel()
        elif status == "completed":
            booking.status = "completed"
        db.session.commit()
        return booking.id


def reject(client, examiner_id):
    token = csrf_token(client, "/admin/examiners")
    return client.post(f"/admin/examiners/{examiner_id}/reject", data={"csrf_token": token})


def approval_of(app, examiner_id):
    with app.app_context():
        return db.session.get(User, examiner_id).approval_status


def bookings_snapshot(app):
    with app.app_context():
        return [(b.id, b.status, b.cancelled_at) for b in Booking.query.order_by(Booking.id)]


def exam_page(client, world):
    return client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)


def book(client, slot_id):
    token = csrf_token(client, "/student/dashboard")
    return client.post(f"/student/slots/{slot_id}/book", data={"csrf_token": token})


def student_bookings(app, student_id):
    with app.app_context():
        return Booking.query.filter_by(student_id=student_id).all()


# Rejecting examiners


@pytest.mark.parametrize("status", ["booked", "completed"])
def test_examiner_with_active_bookings_cannot_be_rejected(app, admin_client, create_user, world, status):
    add_booking(app, create_user, world["slots"]["first"], "booked.student@example.com", status=status)
    before = bookings_snapshot(app)

    response = reject(admin_client, world["examiners"]["first"])

    assert response.status_code == 302
    assert approval_of(app, world["examiners"]["first"]) == "approved"
    assert bookings_snapshot(app) == before
    html = admin_client.get("/admin/examiners").get_data(as_text=True)
    assert "Test User has 1 active booking(s) in their slots and cannot be rejected." in html


def test_refused_rejection_keeps_evaluations_and_scores(app, admin_client, create_user, world):
    booking_id = add_booking(app, create_user, world["slots"]["first"], "done@example.com", status="completed")
    with app.app_context():
        criterion = RubricCriterion(examination_id=world["exam"], criterion_name="Clarity", maximum_marks=10,
                                    weightage=100)
        evaluation = Evaluation(booking_id=booking_id, status="submitted", total_marks=0, remarks="Absent")
        db.session.add_all([criterion, evaluation])
        db.session.flush()
        db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion=criterion, marks_awarded=0))
        db.session.commit()

    reject(admin_client, world["examiners"]["first"])

    assert approval_of(app, world["examiners"]["first"]) == "approved"
    with app.app_context():
        assert Evaluation.query.filter_by(booking_id=booking_id, status="submitted").count() == 1
        assert EvaluationScore.query.count() == 1


def test_cancelled_bookings_do_not_block_rejection(app, admin_client, create_user, world):
    add_booking(app, create_user, world["slots"]["first"], "gone@example.com", status="cancelled")
    before = bookings_snapshot(app)

    reject(admin_client, world["examiners"]["first"])

    assert approval_of(app, world["examiners"]["first"]) == "rejected"
    assert bookings_snapshot(app) == before  # the cancelled booking is kept as history
    assert "Test User has been rejected." in admin_client.get("/admin/examiners").get_data(as_text=True)


def test_examiner_with_slots_but_no_bookings_can_be_rejected(app, admin_client, world):
    reject(admin_client, world["examiners"]["first"])

    assert approval_of(app, world["examiners"]["first"]) == "rejected"
    with app.app_context():
        assert db.session.get(ExaminationSlot, world["slots"]["first"]) is not None


def test_bookings_with_another_examiner_do_not_block_rejection(app, admin_client, create_user, world):
    add_booking(app, create_user, world["slots"]["second"], "other@example.com")

    reject(admin_client, world["examiners"]["first"])

    assert approval_of(app, world["examiners"]["first"]) == "rejected"
    assert approval_of(app, world["examiners"]["second"]) == "approved"


def test_approving_is_not_blocked_by_bookings(app, admin_client, create_user, world):
    add_booking(app, create_user, world["slots"]["first"], "booked.student@example.com")
    set_examiner(app, world["examiners"]["first"], approval_status="pending")  # simulate a pending examiner

    token = csrf_token(admin_client, "/admin/examiners")
    admin_client.post(f"/admin/examiners/{world['examiners']['first']}/approve", data={"csrf_token": token})

    assert approval_of(app, world["examiners"]["first"]) == "approved"


# Slots of unavailable examiners


@pytest.mark.parametrize(
    "change",
    [{"approval_status": "rejected"}, {"approval_status": "pending"}, {"is_active": False}],
    ids=["rejected", "pending", "inactive"],
)
def test_unavailable_examiners_slots_are_hidden_and_unbookable(app, client, users, world, change):
    set_examiner(app, world["examiners"]["first"], **change)
    login(client, users["student"])

    html = exam_page(client, world)
    assert "15 Jan 2030" not in html  # first examiner's slot is hidden
    assert "16 Jan 2030" in html  # the other examiner's slot is still offered

    response = book(client, world["slots"]["first"])

    assert response.status_code == 302
    assert student_bookings(app, world["student"]) == []
    assert "This slot is no longer available." in exam_page(client, world)


def test_available_examiners_slots_remain_bookable(app, client, users, world):
    login(client, users["student"])

    assert "15 Jan 2030" in exam_page(client, world)
    assert book(client, world["slots"]["first"]).status_code == 302
    assert [b.slot_id for b in student_bookings(app, world["student"])] == [world["slots"]["first"]]


def test_rejected_examiner_flow_end_to_end(app, admin_client, users, world):
    """An examiner with no bookings is rejected; students then cannot reach their slot."""
    reject(admin_client, world["examiners"]["first"])
    student = app.test_client()  # admin_client already holds the admin's session
    login(student, users["student"])

    book(student, world["slots"]["first"])

    assert student_bookings(app, world["student"]) == []
    assert book(student, world["slots"]["second"]).status_code == 302
    assert len(student_bookings(app, world["student"])) == 1
