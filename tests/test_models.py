from datetime import datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.models import (
    Booking,
    Course,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminerAssignment,
    RubricCriterion,
    User,
)


def test_sqlite_foreign_keys_are_enforced(db):
    assert db.session.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_password_is_hashed(db):
    user = User(name="A", email="a@example.com", password="plain-text-pw", role="student")
    db.session.add(user)
    db.session.commit()

    assert "plain-text-pw" not in user.password_hash
    assert user.check_password("plain-text-pw")
    assert not user.check_password("wrong")


def test_email_is_normalized_and_unique(db):
    db.session.add(User(name="A", email="  Mixed@Example.COM ", password="pw123456", role="student"))
    db.session.commit()
    assert User.query.one().email == "mixed@example.com"

    db.session.add(User(name="B", email="MIXED@example.com", password="pw123456", role="student"))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_invalid_role_rejected(db):
    with pytest.raises(ValueError):
        User(name="A", email="a@example.com", password="pw123456", role="superuser")


def test_slot_status_follows_capacity(db, student, make_slot):
    slot = make_slot(capacity=1)
    assert slot.status == "available"

    booking = Booking(student=student, slot=slot)
    db.session.add(booking)
    db.session.flush()
    slot.refresh_status()
    assert slot.status == "full"

    booking.cancel()
    db.session.flush()
    slot.refresh_status()
    assert slot.status == "available"

    # Cancelled and completed slots keep their status.
    slot.status = "cancelled"
    slot.refresh_status()
    assert slot.status == "cancelled"


def test_course_code_unique(db):
    db.session.add(Course(code="CS101", name="Intro"))
    db.session.commit()
    db.session.add(Course(code="cs101", name="Duplicate"))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_examination_requires_existing_course(db):
    db.session.add(
        Examination(course_id=999, name="X", exam_type="viva", duration_minutes=10, maximum_marks=10)
    )
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_examination_validates_duration_and_marks(db):
    with pytest.raises(ValueError):
        Examination(name="X", exam_type="viva", duration_minutes=0, maximum_marks=10)
    with pytest.raises(ValueError):
        Examination(name="X", exam_type="viva", duration_minutes=10, maximum_marks=-5)


def test_examination_window_order_checked_by_database(db, exam):
    exam.booking_start = datetime(2026, 11, 2)
    exam.booking_end = datetime(2026, 11, 1)
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_relationships(db, exam, examiner, make_slot):
    criterion = RubricCriterion(examination=exam, criterion_name="Clarity", maximum_marks=10, weightage=50)
    db.session.add_all([criterion, ExaminerAssignment(examination=exam, examiner=examiner)])
    db.session.commit()
    slot = make_slot()

    assert exam.course.examinations == [exam]
    assert exam.rubric_criteria == [criterion]
    assert exam.examiner_assignments[0].examiner is examiner
    assert examiner.examiner_assignments[0].examination is exam
    assert exam.slots == [slot]
    assert examiner.slots == [slot]


def test_duplicate_examiner_assignment_rejected(db, exam, examiner):
    db.session.add(ExaminerAssignment(examination=exam, examiner=examiner))
    db.session.commit()
    db.session.add(ExaminerAssignment(examination=exam, examiner=examiner))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_assignment_requires_examiner_role(db, exam, student):
    db.session.add(ExaminerAssignment(examination=exam, examiner=student))
    with pytest.raises(ValueError, match="examiner role"):
        db.session.commit()


def test_slot_capacity_must_be_positive(db, make_slot):
    with pytest.raises(ValueError):
        make_slot(capacity=0)


def test_availability_is_derived_from_active_bookings(db, student, make_slot):
    slot = make_slot(capacity=2)
    assert slot.available_seats() == 2

    booking = Booking(student=student, slot=slot)
    db.session.add(booking)
    db.session.commit()
    assert booking.examination_id == slot.examination_id
    assert slot.available_seats() == 1

    booking.cancel()
    db.session.commit()
    assert slot.available_seats() == 2


def test_one_active_booking_per_student_per_examination(db, student, make_slot):
    slot_a = make_slot()
    slot_b = make_slot()

    db.session.add(Booking(student=student, slot=slot_a))
    db.session.commit()

    # A different slot of the same examination must still be rejected.
    db.session.add(Booking(student=student, slot=slot_b))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_rebooking_after_cancellation_keeps_history(db, student, make_slot):
    slot_a = make_slot()
    slot_b = make_slot()
    first = Booking(student=student, slot=slot_a)
    db.session.add(first)
    db.session.commit()

    first.cancel()
    db.session.add(Booking(student=student, slot=slot_b))
    db.session.commit()

    bookings = Booking.query.filter_by(student_id=student.id).order_by(Booking.id).all()
    assert [b.status for b in bookings] == ["cancelled", "booked"]
    assert bookings[0].cancelled_at is not None


def test_student_can_book_different_examinations(db, exam, student, make_slot):
    other_exam = Examination(
        course=exam.course, name="Viva 2", exam_type="viva", duration_minutes=30, maximum_marks=50
    )
    db.session.add(other_exam)
    db.session.commit()

    slot_a = make_slot()
    slot_b = make_slot(examination=other_exam)
    db.session.add_all([Booking(student=student, slot=slot_a), Booking(student=student, slot=slot_b)])
    db.session.commit()
    assert len(student.bookings) == 2


def test_booking_examination_must_match_slot(db, exam, student, make_slot):
    other_exam = Examination(
        course=exam.course, name="Viva 2", exam_type="viva", duration_minutes=30, maximum_marks=50
    )
    db.session.add(other_exam)
    db.session.commit()

    slot = make_slot()
    db.session.add(Booking(student=student, slot_id=slot.id, examination_id=other_exam.id))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_only_students_can_book(db, examiner, make_slot):
    db.session.add(Booking(student=examiner, slot=make_slot()))
    with pytest.raises(ValueError, match="Only students"):
        db.session.commit()


def _evaluated_booking(db, exam, student, make_slot):
    booking = Booking(student=student, slot=make_slot())
    criterion = RubricCriterion(examination=exam, criterion_name="Clarity", maximum_marks=10, weightage=100)
    evaluation = Evaluation(booking=booking)
    db.session.add_all([booking, criterion, evaluation])
    db.session.commit()
    return evaluation, criterion


def test_one_evaluation_per_booking(db, exam, student, make_slot):
    evaluation, _ = _evaluated_booking(db, exam, student, make_slot)
    assert evaluation.booking.evaluation is evaluation

    db.session.add(Evaluation(booking_id=evaluation.booking_id))
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_duplicate_score_for_criterion_rejected(db, exam, student, make_slot):
    evaluation, criterion = _evaluated_booking(db, exam, student, make_slot)
    db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion=criterion, marks_awarded=7))
    db.session.commit()
    assert evaluation.scores[0].rubric_criterion is criterion

    db.session.add(
        EvaluationScore(evaluation_id=evaluation.id, rubric_criterion_id=criterion.id, marks_awarded=5)
    )
    with pytest.raises(IntegrityError):
        db.session.commit()


def test_score_cannot_exceed_criterion_maximum(db, exam, student, make_slot):
    evaluation, criterion = _evaluated_booking(db, exam, student, make_slot)
    db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion=criterion, marks_awarded=11))
    with pytest.raises(ValueError, match="maximum"):
        db.session.commit()


def test_total_marks_cannot_exceed_examination_maximum(db, exam, student, make_slot):
    evaluation, _ = _evaluated_booking(db, exam, student, make_slot)
    evaluation.total_marks = 150
    with pytest.raises(ValueError, match="maximum"):
        db.session.commit()


def test_role_check_uses_changed_foreign_key_id(db, exam, examiner, student):
    assignment = ExaminerAssignment(examination=exam, examiner=examiner)
    db.session.add(assignment)
    db.session.commit()
    assert assignment.examiner is examiner  # relationship loaded

    # Changing only the id must not be validated against the stale relationship.
    assignment.examiner_id = student.id
    with pytest.raises(ValueError, match="examiner role"):
        db.session.commit()


def test_booking_evaluation_and_score_in_one_flush(db, exam, student, make_slot):
    slot = make_slot()
    criterion = RubricCriterion(examination=exam, criterion_name="Clarity", maximum_marks=10, weightage=100)
    db.session.add(criterion)
    db.session.commit()

    booking = Booking(student=student, slot=slot)
    evaluation = Evaluation(booking=booking, total_marks=8)
    score = EvaluationScore(evaluation=evaluation, rubric_criterion=criterion, marks_awarded=8)
    db.session.add_all([score, evaluation, booking])
    db.session.commit()
    assert booking.examination_id == exam.id
