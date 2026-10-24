"""Examiner API: assigned examinations, slots, booked students and evaluation."""

from flask import Blueprint, jsonify, request
from flask_jwt_extended import current_user

from backend.api.serializers import booking_json, evaluation_json, exam_json, slot_json
from backend.auth import role_required
from backend.cache import invalidate_exam, invalidate_stats
from backend.models import (
    BOOKING_CANCELLED,
    Booking,
    Course,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    User,
)
from backend.services import evaluations as evaluation_rules
from backend.services import slots as slot_rules
from backend.services.windows import slot_creation_block_reason, slot_has_started
from backend.utils import ApiError, Payload

examiner_api = Blueprint("examiner", __name__)


@examiner_api.before_request
@role_required("examiner")
def _examiner_only():
    """Every route in this blueprint is examiner-only."""


def my_exams():
    return (
        Examination.query.join(ExaminerAssignment, ExaminerAssignment.examination_id == Examination.id)
        .join(Course)
        .filter(ExaminerAssignment.examiner_id == current_user.id)
        .order_by(Course.code, Examination.name)
        .all()
    )


def my_slots_query(exam_id=None):
    query = ExaminationSlot.query.filter_by(examiner_id=current_user.id)
    if exam_id is not None:
        query = query.filter_by(examination_id=exam_id)
    return query.order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)


def exam_row(exam):
    data = exam_json(exam)
    statuses = [s.status for s in my_slots_query(exam.id) if s.status != "cancelled"]
    data["my_slots"] = len(statuses)
    data["my_completed"] = bool(statuses) and all(s == "completed" for s in statuses)
    data["slot_creation_block_reason"] = slot_creation_block_reason(exam)
    return data


def my_bookings_query(exam_id=None):
    query = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .join(User, Booking.student_id == User.id)
        .filter(ExaminationSlot.examiner_id == current_user.id, Booking.status != BOOKING_CANCELLED)
    )
    if exam_id is not None:
        query = query.filter(Booking.examination_id == exam_id)
    return query.order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time, User.name)


@examiner_api.get("/dashboard")
def dashboard():
    exams = my_exams()
    slots = my_slots_query().filter(ExaminationSlot.status != "cancelled").all()
    upcoming = [s for s in slots if not slot_has_started(s) and s.status != "completed"]
    bookings = my_bookings_query().all()
    pending = [
        b for b in bookings
        if b.status == "booked" and slot_has_started(b.slot) and evaluation_rules.needs_evaluation(b)
    ]
    return jsonify(
        counts={
            "assigned_exams": len(exams),
            "slots": len(slots),
            "upcoming_slots": len(upcoming),
            "booked_students": sum(1 for b in bookings if b.status == "booked"),
            "evaluated": sum(1 for b in bookings if b.status == "completed"),
            "pending_evaluations": len(pending),
        },
        examinations=[exam_row(e) for e in exams],
        upcoming_slots=[slot_json(s) for s in upcoming[:10]],
        pending_evaluations=[booking_json(b) for b in pending[:20]],
    )


@examiner_api.get("/examinations")
def examinations():
    return jsonify(examinations=[exam_row(e) for e in my_exams()])


@examiner_api.get("/examinations/<int:exam_id>")
def examination(exam_id):
    exam = slot_rules.assigned_examination(exam_id, current_user)
    return jsonify(
        examination=exam_row(exam),
        criteria=evaluation_rules.cached_rubric(exam)["criteria"],
        slots=[slot_json(s) for s in my_slots_query(exam.id).all()],
    )


@examiner_api.post("/examinations/<int:exam_id>/complete")
def complete_examination(exam_id):
    exam = slot_rules.assigned_examination(exam_id, current_user)
    exam_completed = slot_rules.complete_examination(exam, current_user)
    invalidate_exam(exam.id)
    message = "Your slots for this examination are marked as completed."
    if exam_completed:
        message += " All slots are done, so the examination is now completed."
    return jsonify(message=message, examination=exam_row(exam))


def read_slot(payload):
    values = {
        "exam_date": payload.date("exam_date", required=True),
        "start_time": payload.time("start_time", required=True),
        "end_time": payload.time("end_time", required=True),
        "capacity": payload.number("capacity", required=True, integer=True, min_value=1, max_value=500),
        "meeting_link": payload.text("meeting_link", max_len=500, pattern=r"^https?://\S+$",
                                     message="Enter a link starting with http:// or https://."),
        "notes": payload.text("notes", max_len=1000),
    }
    payload.raise_if_errors()
    return values


@examiner_api.post("/examinations/<int:exam_id>/slots")
def create_slot(exam_id):
    exam = slot_rules.assigned_examination(exam_id, current_user)
    reason = slot_creation_block_reason(exam)
    if reason:
        raise ApiError(reason, 409)
    slot = slot_rules.save_slot(exam, ExaminationSlot(), current_user.id, read_slot(Payload(request.get_json(silent=True))))
    invalidate_exam(exam.id)
    return jsonify(message="Slot created.", slot=slot_json(slot)), 201


@examiner_api.post("/examinations/<int:exam_id>/slots/bulk")
def create_slot_series(exam_id):
    exam = slot_rules.assigned_examination(exam_id, current_user)
    reason = slot_creation_block_reason(exam)
    if reason:
        raise ApiError(reason, 409)
    payload = Payload(request.get_json(silent=True))
    slot_minutes = payload.number("slot_minutes", integer=True, min_value=1, max_value=24 * 60) or exam.duration_minutes
    values = read_slot(payload)
    slots = slot_rules.create_slot_series(exam, current_user.id, values, slot_minutes)
    invalidate_exam(exam.id)
    return jsonify(message=f"{len(slots)} slots created.", slots=[slot_json(s) for s in slots]), 201


@examiner_api.put("/slots/<int:slot_id>")
def update_slot(slot_id):
    slot = slot_rules.own_slot(slot_id, current_user)
    reason = slot_rules.examiner_edit_block_reason(slot)
    if reason:
        raise ApiError(reason, 409)
    slot_rules.save_slot(slot.examination, slot, current_user.id, read_slot(Payload(request.get_json(silent=True))))
    invalidate_exam(slot.examination_id)
    return jsonify(message="Slot updated.", slot=slot_json(slot))


@examiner_api.delete("/slots/<int:slot_id>")
def remove_slot(slot_id):
    slot = slot_rules.own_slot(slot_id, current_user)
    exam_id = slot.examination_id
    # Slots can be removed only before booking begins; later changes go through the Admin.
    reason = slot_rules.examiner_edit_block_reason(slot)
    if reason:
        raise ApiError(reason, 409)
    outcome = slot_rules.remove_slot(slot)
    invalidate_exam(exam_id)
    return jsonify(message="Slot deleted." if outcome == "deleted" else "Slot cancelled.", outcome=outcome)


@examiner_api.post("/slots/<int:slot_id>/complete")
def complete_slot(slot_id):
    slot = slot_rules.own_slot(slot_id, current_user)
    slot_rules.complete_slot(slot)
    invalidate_exam(slot.examination_id)
    return jsonify(message="Slot marked as completed.", slot=slot_json(slot))


@examiner_api.get("/examinations/<int:exam_id>/students")
def students(exam_id):
    exam = slot_rules.assigned_examination(exam_id, current_user)
    bookings = my_bookings_query(exam.id).all()
    return jsonify(
        examination=exam_json(exam),
        rubric_ready=evaluation_rules.rubric_ready(exam),
        bookings=[
            dict(booking_json(b), can_evaluate=evaluation_rules.evaluation_block_reason(b) is None)
            for b in bookings
        ],
    )


@examiner_api.get("/students")
def all_students():
    bookings = my_bookings_query().all()
    return jsonify(
        bookings=[
            dict(booking_json(b), can_evaluate=evaluation_rules.evaluation_block_reason(b) is None)
            for b in bookings
        ]
    )


@examiner_api.get("/bookings/<int:booking_id>/evaluation")
def get_evaluation(booking_id):
    booking = evaluation_rules.own_booking(booking_id, current_user)
    exam = booking.slot.examination
    return jsonify(
        booking=booking_json(booking),
        examination=exam_json(exam),
        criteria=evaluation_rules.cached_rubric(exam)["criteria"],
        evaluation=evaluation_json(booking.evaluation),
        block_reason=evaluation_rules.evaluation_block_reason(booking),
    )


@examiner_api.put("/bookings/<int:booking_id>/evaluation")
def save_evaluation(booking_id):
    booking = evaluation_rules.own_booking(booking_id, current_user)
    payload = Payload(request.get_json(silent=True))
    remarks = payload.text("remarks", max_len=2000)
    submit = payload.boolean("submit")
    raw_scores = payload.data.get("scores") or {}
    if not isinstance(raw_scores, dict):
        raw_scores = {}
    marks = {}
    scores = Payload({str(k): v for k, v in raw_scores.items()})
    for criterion in booking.slot.examination.rubric_criteria:
        marks[criterion.id] = scores.number(str(criterion.id))
    for key, message in scores.errors.items():
        payload.error(f"score_{key}", message)
    payload.raise_if_errors()

    evaluation = evaluation_rules.save_evaluation(booking, marks, remarks, submit)
    invalidate_stats()
    message = f"Evaluation for {booking.student.name} submitted." if submit else "Draft saved."
    return jsonify(message=message, evaluation=evaluation_json(evaluation))


@examiner_api.post("/bookings/<int:booking_id>/absent")
def mark_absent(booking_id):
    booking = evaluation_rules.own_booking(booking_id, current_user)
    remarks = Payload(request.get_json(silent=True)).text("remarks", max_len=2000)
    evaluation = evaluation_rules.save_evaluation(booking, {}, remarks, submit=True, absent=True)
    invalidate_stats()
    return jsonify(message=f"{booking.student.name} marked absent.", evaluation=evaluation_json(evaluation))
