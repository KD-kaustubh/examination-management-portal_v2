"""Rubrics, evaluations and result publication.

Rubric weightages are percentages of the examination total and must reach
exactly 100% before evaluation can start; criteria can be added one at a
time, so only going over 100% is refused. Drafts may be partial and have no
total; submitting needs every criterion, computes the weighted total on the
server, marks the booking completed and locks the evaluation.
"""

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError

from backend.cache import cached, rubric_key
from backend.models import (
    BOOKING_CANCELLED,
    BOOKING_COMPLETED,
    Booking,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationSlot,
    RubricCriterion,
    User,
    db,
    utcnow,
)
from backend.services.windows import slot_has_started
from backend.utils import ApiError, field_error, not_found

RUBRIC_LOCKED_MESSAGE = "The rubric is locked because this examination already has evaluations."
LOCKED_EVALUATION_STATUSES = ("submitted", "published")


def exam_has_evaluations(exam):
    """True once any evaluation (even a draft) exists for the examination."""
    return (
        Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
        .filter(Booking.examination_id == exam.id)
        .first()
        is not None
    )


def rubric_locked(exam):
    return exam_has_evaluations(exam)


def total_weightage(exam, exclude_id=None):
    query = db.session.query(func.coalesce(func.sum(RubricCriterion.weightage), 0)).filter(
        RubricCriterion.examination_id == exam.id
    )
    if exclude_id is not None:
        query = query.filter(RubricCriterion.id != exclude_id)
    return round(query.scalar(), 2)


def rubric_ready(exam):
    return len(exam.rubric_criteria) > 0 and total_weightage(exam) == 100


def sorted_criteria(exam):
    return sorted(exam.rubric_criteria, key=lambda c: c.id)


def criterion_json(criterion):
    return {
        "id": criterion.id,
        "examination_id": criterion.examination_id,
        "criterion_name": criterion.criterion_name,
        "maximum_marks": criterion.maximum_marks,
        "weightage": criterion.weightage,
        "description": criterion.description,
    }


def cached_rubric(exam):
    """The rubric as JSON, from Redis when possible (dropped by invalidate_exam)."""

    def build():
        return {
            "criteria": [criterion_json(c) for c in sorted_criteria(exam)],
            "total_weightage": total_weightage(exam),
        }

    return cached(rubric_key(exam.id), build)


def save_criterion(exam, criterion, values):
    """values: criterion_name, maximum_marks, weightage, description."""
    if rubric_locked(exam):
        raise ApiError(RUBRIC_LOCKED_MESSAGE, 409)
    name = values["criterion_name"]
    duplicate = RubricCriterion.query.filter(
        RubricCriterion.examination_id == exam.id,
        func.lower(RubricCriterion.criterion_name) == name.lower(),
        RubricCriterion.id != criterion.id,
    ).first()
    if duplicate is not None:
        raise field_error(
            "criterion_name", f"This examination already has a criterion called {duplicate.criterion_name}."
        )

    # When editing, leave this criterion's old weightage out of the total.
    others = total_weightage(exam, exclude_id=criterion.id)
    if round(others + values["weightage"], 2) > 100:
        raise field_error(
            "weightage",
            f"Total weightage would be {round(others + values['weightage'], 2):g}%. "
            f"Only {round(100 - others, 2):g}% is left for this criterion.",
        )

    criterion.examination_id = exam.id
    criterion.criterion_name = name
    criterion.maximum_marks = values["maximum_marks"]
    criterion.weightage = values["weightage"]
    criterion.description = values.get("description")
    try:
        db.session.add(criterion)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise field_error("criterion_name", "This examination already has a criterion with that name.")
    except ValueError as exc:
        db.session.rollback()
        raise ApiError(f"Could not save the criterion: {exc}")
    return criterion


def delete_criterion(criterion):
    if rubric_locked(criterion.examination):
        raise ApiError(RUBRIC_LOCKED_MESSAGE, 409)
    # No evaluations exist, so no scores can point at this criterion.
    db.session.delete(criterion)
    db.session.commit()


def weighted_total(exam, criteria, marks):
    """sum(marks / criterion max * weightage / 100 * exam max), rounded to 2 places."""
    total = sum(marks[c.id] / c.maximum_marks * c.weightage / 100 * exam.maximum_marks for c in criteria)
    return round(total, 2)


def own_booking(booking_id, examiner):
    """A non-cancelled booking in one of the examiner's slots; 404 otherwise."""
    booking = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(
            Booking.id == booking_id,
            ExaminationSlot.examiner_id == examiner.id,
            Booking.status != BOOKING_CANCELLED,
        )
        .first()
    )
    if booking is None:
        raise not_found("Booking")
    return booking


def evaluation_status(booking):
    return booking.evaluation.status if booking.evaluation is not None else "not_started"


def evaluation_block_reason(booking):
    """Why the examiner cannot edit this evaluation now, or None."""
    evaluation = booking.evaluation
    if evaluation is not None and evaluation.status in LOCKED_EVALUATION_STATUSES:
        return "This evaluation has been submitted and can no longer be edited."
    if not slot_has_started(booking.slot):
        return "You can evaluate this student once their slot has started."
    # An evaluation locks the rubric, so it must be complete before the first draft.
    if not rubric_ready(booking.slot.examination):
        return "The rubric must have criteria totalling exactly 100% before evaluation can start."
    return None


def save_evaluation(booking, marks, remarks, submit, absent=False):
    """marks: {criterion_id: float or None}. Saves a draft or submits.

    An absent student is submitted with 0 for every criterion.
    """
    reason = evaluation_block_reason(booking)
    if reason:
        raise ApiError(reason, 409)
    exam = booking.slot.examination
    criteria = sorted_criteria(exam)
    if absent:
        marks = {c.id: 0.0 for c in criteria}
        remarks = remarks or "Absent"
        submit = True

    errors = {}
    for c in criteria:
        value = marks.get(c.id)
        if value is None:
            if submit:
                errors[f"score_{c.id}"] = "A score is required to submit."
        elif not 0 <= value <= c.maximum_marks:
            errors[f"score_{c.id}"] = f"Enter marks from 0 to {c.maximum_marks:g}."
    if errors:
        raise ApiError("Please correct the highlighted scores.", 400, errors)

    evaluation = booking.evaluation or Evaluation(booking=booking)
    evaluation.examiner_id = booking.slot.examiner_id
    existing = {score.rubric_criterion_id: score for score in evaluation.scores}
    for criterion in criteria:
        value, score = marks.get(criterion.id), existing.get(criterion.id)
        if value is None:
            if score is not None:
                # The examiner cleared this box on a draft, so drop that score.
                evaluation.scores.remove(score)
        elif score is not None:
            score.marks_awarded = value
        else:
            evaluation.scores.append(EvaluationScore(rubric_criterion=criterion, marks_awarded=value))

    evaluation.remarks = remarks
    evaluation.is_absent = absent
    if submit:
        evaluation.total_marks = weighted_total(exam, criteria, marks)
        evaluation.status = "submitted"
        evaluation.evaluated_at = utcnow()
        booking.status = BOOKING_COMPLETED  # a completed booking can no longer be cancelled
    else:
        evaluation.total_marks = None
        evaluation.status = "draft"

    try:
        db.session.add(evaluation)
        db.session.commit()  # evaluation, scores and booking status are saved together
    except IntegrityError:
        db.session.rollback()
        raise ApiError("This evaluation was changed by another request. Please reload and try again.", 409)
    except ValueError as exc:
        db.session.rollback()
        raise ApiError(f"Could not save the evaluation: {exc}")
    return evaluation


# Admin progress and result publication.


def eligible_bookings(exam):
    """Every non-cancelled booking of the examination, each listed once."""
    return (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .join(User, Booking.student_id == User.id)
        .filter(Booking.examination_id == exam.id, Booking.status != BOOKING_CANCELLED)
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time, User.name)
        .all()
    )


def needs_evaluation(booking):
    return booking.evaluation is None or booking.evaluation.status != "submitted"


def publication_block_reason(exam, bookings):
    """Why results cannot be published now, or None if they can."""
    if exam.results_published:
        return "Results for this examination are already published."
    if exam.status not in ("closed", "completed"):
        return "Close booking for this examination before publishing results."
    if not bookings:
        return "There are no bookings to publish results for."
    outstanding = sum(1 for b in bookings if needs_evaluation(b))
    if outstanding:
        return f"{outstanding} booking(s) still need a submitted evaluation."
    return None


def progress_counts(exam, bookings):
    statuses = [evaluation_status(b) for b in bookings]
    counts = {
        "eligible": len(bookings),
        "submitted": sum(1 for s in statuses if s in LOCKED_EVALUATION_STATUSES),
        "draft": statuses.count("draft"),
        "not_started": statuses.count("not_started"),
        "cancelled": Booking.query.filter_by(examination_id=exam.id, status=BOOKING_CANCELLED).count(),
    }
    counts["outstanding"] = counts["eligible"] - counts["submitted"]
    return counts


def result_stats(exam, bookings):
    """Marks summary of the submitted evaluations; absent students are counted, not averaged."""
    done = [b.evaluation for b in bookings
            if b.evaluation is not None and b.evaluation.status in LOCKED_EVALUATION_STATUSES]
    marks = [e.total_marks for e in done if not e.is_absent]
    average = round(sum(marks) / len(marks), 2) if marks else None
    return {
        "evaluated": len(done),
        "absent": sum(1 for e in done if e.is_absent),
        "average": average,
        "highest": max(marks) if marks else None,
        "lowest": min(marks) if marks else None,
        "average_percent": round(average / exam.maximum_marks * 100, 1) if marks else None,
    }


def publish_results(exam):
    # Recheck everything here; the button being visible proves nothing.
    bookings = eligible_bookings(exam)
    reason = publication_block_reason(exam, bookings)
    if reason:
        raise ApiError(reason, 409)
    published_at = utcnow()
    try:
        for booking in bookings:
            booking.evaluation.status = "published"
            booking.evaluation.published_at = published_at
        exam.results_published = True
        exam.status = "completed"
        db.session.commit()  # all evaluations and the flag change together, or not at all
    except (IntegrityError, OperationalError, ValueError):
        db.session.rollback()
        raise ApiError("Results could not be published, so nothing was changed. Please try again.", 409)
    return bookings


def published_results_query(student_id):
    """The student's published evaluations; every result view starts here."""
    return (
        Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
        .join(Examination, Booking.examination_id == Examination.id)
        .filter(
            Booking.student_id == student_id,
            Evaluation.status == "published",
            Examination.results_published.is_(True),
        )
    )


def pending_evaluations_query(examiner_id=None):
    """Active bookings without a submitted evaluation (drafts included)."""
    query = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .outerjoin(Evaluation, Evaluation.booking_id == Booking.id)
        .filter(
            Booking.status == "booked",
            (Evaluation.id.is_(None)) | (Evaluation.status == "draft"),
        )
    )
    if examiner_id is not None:
        query = query.filter(ExaminationSlot.examiner_id == examiner_id)
    return query
