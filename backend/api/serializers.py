"""Model -> JSON conversion for API responses."""

from backend.models import BOOKING_CANCELLED
from backend.services.evaluations import criterion_json  # noqa: F401  (re-exported)
from backend.services.windows import (
    STATUS_LABELS,
    booking_window_state,
    is_bookable,
    slot_has_started,
    slot_window_state,
)
from backend.utils import iso_date, iso_local, iso_time

EXAM_TYPE_LABELS = {
    "viva": "Viva",
    "practical": "Practical",
    "project_demo": "Project Demo",
    "assessment": "Assessment",
}


def user_json(user):
    if user is None:
        return None
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "department": user.department,
        "phone": user.phone,
        "designation": user.designation,
        "proctor_id": user.proctor_id,
        "created_at": iso_local(user.created_at),
    }


def user_brief(user):
    if user is None:
        return None
    return {"id": user.id, "name": user.name, "email": user.email, "proctor_id": user.proctor_id}


def examiner_brief(user, student_view=False):
    """Students only ever see the examiner's proctor ID, never their name."""
    if user is None:
        return None
    return {"proctor_id": user.proctor_id} if student_view else user_brief(user)


def course_json(course):
    return {
        "id": course.id,
        "code": course.code,
        "name": course.name,
        "description": course.description,
        "status": course.status,
        "exam_count": len(course.examinations),
        "created_at": iso_local(course.created_at),
    }


def course_brief(course):
    return {"id": course.id, "code": course.code, "name": course.name, "status": course.status}


def exam_json(exam, details=True):
    data = {
        "id": exam.id,
        "course": course_brief(exam.course),
        "name": exam.name,
        "exam_type": exam.exam_type,
        "exam_type_label": EXAM_TYPE_LABELS.get(exam.exam_type, exam.exam_type),
        "duration_minutes": exam.duration_minutes,
        "maximum_marks": exam.maximum_marks,
        "slot_creation_start": iso_local(exam.slot_creation_start),
        "slot_creation_end": iso_local(exam.slot_creation_end),
        "booking_start": iso_local(exam.booking_start),
        "booking_end": iso_local(exam.booking_end),
        "status": exam.status,
        "status_label": STATUS_LABELS.get(exam.status, exam.status),
        "results_published": exam.results_published,
        "instructions": exam.instructions,
        "slot_window": slot_window_state(exam),
        "booking_window": booking_window_state(exam),
        "bookable": is_bookable(exam),
    }
    if details:
        weightage = round(sum(c.weightage for c in exam.rubric_criteria), 2)
        data.update(
            {
                "rubric_total": weightage,
                "rubric_ready": bool(exam.rubric_criteria) and weightage == 100,
                "criteria_count": len(exam.rubric_criteria),
                "examiner_count": len(exam.examiner_assignments),
                "slot_count": sum(1 for s in exam.slots if s.status != "cancelled"),
            }
        )
    return data


def exam_brief(exam):
    return {
        "id": exam.id,
        "name": exam.name,
        "exam_type": exam.exam_type,
        "exam_type_label": EXAM_TYPE_LABELS.get(exam.exam_type, exam.exam_type),
        "status": exam.status,
        "course_code": exam.course.code,
        "course_name": exam.course.name,
        "maximum_marks": exam.maximum_marks,
        "duration_minutes": exam.duration_minutes,
        "results_published": exam.results_published,
    }


def slot_json(slot, booked=None, student_view=False):
    booked = slot.active_booking_count() if booked is None else booked
    return {
        "id": slot.id,
        "examination_id": slot.examination_id,
        "exam_name": slot.examination.name,
        "course_code": slot.examination.course.code,
        "examiner": examiner_brief(slot.examiner, student_view),
        "exam_date": iso_date(slot.exam_date),
        "start_time": iso_time(slot.start_time),
        "end_time": iso_time(slot.end_time),
        "capacity": slot.capacity,
        "booked": booked,
        "available_seats": max(slot.capacity - booked, 0),
        "status": slot.status,
        "meeting_link": slot.meeting_link,
        "notes": slot.notes,
        "started": slot_has_started(slot),
        "waitlist_count": len(slot.waitlist_entries),
    }


def evaluation_json(evaluation, scores=True, student_view=False):
    if evaluation is None:
        return None
    data = {
        "id": evaluation.id,
        "booking_id": evaluation.booking_id,
        "status": evaluation.status,
        "total_marks": evaluation.total_marks,
        "remarks": evaluation.remarks,
        "is_absent": evaluation.is_absent,
        "examiner": examiner_brief(evaluation.examiner, student_view),
        "evaluated_at": iso_local(evaluation.evaluated_at),
        "published_at": iso_local(evaluation.published_at),
    }
    if scores:
        data["scores"] = [
            {
                "criterion_id": s.rubric_criterion_id,
                "criterion_name": s.rubric_criterion.criterion_name,
                "maximum_marks": s.rubric_criterion.maximum_marks,
                "weightage": s.rubric_criterion.weightage,
                "description": s.rubric_criterion.description,
                "marks_awarded": s.marks_awarded,
            }
            for s in sorted(evaluation.scores, key=lambda s: s.rubric_criterion_id)
        ]
    return data


def booking_json(booking, evaluation=False, student_view=False):
    slot = booking.slot
    data = {
        "id": booking.id,
        "status": booking.status,
        "booked_at": iso_local(booking.booked_at),
        "cancelled_at": iso_local(booking.cancelled_at),
        "rescheduled_at": iso_local(booking.rescheduled_at),
        "student": user_brief(booking.student),
        "exam": exam_brief(slot.examination),
        "slot": slot_json(slot, student_view=student_view),
        "evaluation_status": booking.evaluation.status if booking.evaluation else "not_started",
        "is_active": booking.status != BOOKING_CANCELLED,
    }
    if evaluation:
        data["evaluation"] = evaluation_json(booking.evaluation, student_view=student_view)
    return data
