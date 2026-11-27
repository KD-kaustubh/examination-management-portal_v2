"""Student API: browse and book examinations, bookings, results and exports."""

import os
from datetime import timedelta
from urllib.parse import urlencode

from flask import Blueprint, current_app, jsonify, request, send_file
from flask_jwt_extended import current_user
from sqlalchemy import func, or_

from backend.api.serializers import booking_json, course_brief, evaluation_json, exam_json, slot_json
from backend.auth import role_required
from backend.cache import CATALOG_PREFIX, cached, exam_key, invalidate_exam, schedule_key
from backend.models import (
    BOOKING_BOOKED,
    BOOKING_CANCELLED,
    EXAM_STATUSES,
    EXAM_TYPES,
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExportJob,
    User,
    WaitlistEntry,
    db,
)
from backend.services import bookings as booking_rules
from backend.services.evaluations import published_results_query
from backend.services.windows import bookable_filter, slot_has_started
from backend.tasks import export_history_csv, queue_task, queue_waitlist_emails, send_booking_email
from backend.utils import ApiError, id_arg, like, not_found, query_text, utcnow

student_api = Blueprint("student", __name__)

# Time-dependent lists (window open, slot started) are cached only briefly.
CATALOG_TTL = 60
STALE_EXPORT_AFTER = timedelta(minutes=10)

VISIBLE_STATUSES = tuple(s for s in EXAM_STATUSES if s != "draft")


@student_api.before_request
@role_required("student")
def _student_only():
    """Every route in this blueprint is student-only."""


def visible_exam(exam_id):
    """Examinations students may see: not draft, course active."""
    exam = db.session.get(Examination, exam_id)
    if exam is None or exam.status == "draft" or exam.course.status != "active":
        raise not_found("Examination")
    return exam


def catalog(args):
    filters = {k: args.get(k) for k in ("q", "course_id", "exam_type", "status", "bookable") if args.get(k)}
    key = CATALOG_PREFIX + urlencode(sorted(filters.items()))

    def build():
        query = Examination.query.join(Course).filter(
            Course.status == "active", Examination.status.in_(VISIBLE_STATUSES)
        )
        q = query_text(filters)
        if q:
            pattern = like(q)
            query = query.filter(
                or_(
                    Examination.name.ilike(pattern, escape="\\"),
                    Course.code.ilike(pattern, escape="\\"),
                    Course.name.ilike(pattern, escape="\\"),
                )
            )
        if id_arg(filters, "course_id") is not None:
            query = query.filter(Examination.course_id == id_arg(filters, "course_id"))
        if filters.get("exam_type") in EXAM_TYPES:
            query = query.filter(Examination.exam_type == filters["exam_type"])
        if filters.get("status") in VISIBLE_STATUSES:
            query = query.filter(Examination.status == filters["status"])
        if filters.get("bookable") == "1":
            query = bookable_filter(query)
        exams = query.order_by(Course.code, Examination.name).all()
        return [exam_json(e, details=False) for e in exams]

    return cached(key, build, ttl=CATALOG_TTL)


def schedule(exam):
    """Bookable slots of an examination (seat counts included, so booking invalidates it)."""

    def build():
        slots = (
            ExaminationSlot.query.join(User, ExaminationSlot.examiner_id == User.id)
            .filter(
                ExaminationSlot.examination_id == exam.id,
                ExaminationSlot.status.in_(booking_rules.OPEN_SLOT_STATUSES),
                # Hide slots of examiners whose accounts are deactivated.
                User.is_active.is_(True),
            )
            .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)
            .all()
        )
        return [slot_json(s, student_view=True) for s in slots if not slot_has_started(s)]

    return cached(schedule_key(exam.id), build, ttl=CATALOG_TTL)


def my_active_bookings():
    return {
        b.examination_id: b
        for b in Booking.query.filter(Booking.student_id == current_user.id, Booking.status != BOOKING_CANCELLED)
    }


def with_my_booking(exams):
    mine = my_active_bookings()
    for exam in exams:
        booking = mine.get(exam["id"])
        exam["my_booking"] = {"id": booking.id, "status": booking.status, "slot_id": booking.slot_id} if booking else None
    return exams


def my_bookings():
    bookings = (
        Booking.query.filter_by(student_id=current_user.id)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time, Booking.id)
        .all()
    )
    upcoming = [b for b in bookings if b.status == BOOKING_BOOKED and not slot_has_started(b.slot)]
    history = [b for b in reversed(bookings) if b not in upcoming]
    return upcoming, history


def my_waitlist(exam_id=None):
    query = WaitlistEntry.query.filter(WaitlistEntry.student_id == current_user.id)
    if exam_id is not None:
        query = query.join(ExaminationSlot, WaitlistEntry.slot_id == ExaminationSlot.id).filter(
            ExaminationSlot.examination_id == exam_id
        )
    return query.order_by(WaitlistEntry.id).all()


def student_booking_json(booking):
    data = booking_json(booking, student_view=True)
    data["cancel_block_reason"] = booking_rules.cancellation_block_reason(booking)
    data["can_cancel"] = data["cancel_block_reason"] is None
    return data


def result_json(evaluation, scores=False):
    booking = evaluation.booking
    data = evaluation_json(evaluation, scores=scores, student_view=True)
    data["exam"] = booking_json(booking, student_view=True)["exam"]
    data["slot"] = slot_json(booking.slot, student_view=True)
    exam = booking.examination
    data["percentage"] = round(evaluation.total_marks / exam.maximum_marks * 100, 1)
    # Present students only, like the Admin's result statistics.
    average = (
        db.session.query(func.avg(Evaluation.total_marks))
        .join(Booking, Evaluation.booking_id == Booking.id)
        .filter(Booking.examination_id == exam.id, Evaluation.status == "published", Evaluation.is_absent.is_(False))
        .scalar()
    )
    data["class_average_percent"] = round(average / exam.maximum_marks * 100, 1) if average is not None else None
    return data


@student_api.get("/dashboard")
def dashboard():
    upcoming, history = my_bookings()
    available = with_my_booking(catalog({"bookable": "1"}))
    results = published_results_query(current_user.id).order_by(Evaluation.published_at.desc()).limit(5).all()
    open_exams = [e for e in available if not e["my_booking"]]
    open_slots = [
        slot
        for exam in open_exams
        for slot in schedule(db.session.get(Examination, exam["id"]))
        if slot["available_seats"] > 0
    ]
    open_slots.sort(key=lambda s: (s["exam_date"], s["start_time"]))
    return jsonify(
        counts={
            "available_exams": len(open_exams),
            "available_slots": len(open_slots),
            "upcoming": len(upcoming),
            "completed": sum(1 for b in history if b.status == "completed"),
            "results": published_results_query(current_user.id).count(),
        },
        available_exams=open_exams[:6],
        available_slots=open_slots[:8],
        upcoming=[student_booking_json(b) for b in upcoming],
        results=[result_json(r) for r in results],
    )


@student_api.get("/courses")
def courses():
    active = Course.query.filter_by(status="active").order_by(Course.code).all()
    return jsonify(courses=[course_brief(c) for c in active])


@student_api.get("/examinations")
def examinations():
    return jsonify(examinations=with_my_booking(catalog(request.args)))


@student_api.get("/examinations/<int:exam_id>")
def examination(exam_id):
    exam = visible_exam(exam_id)
    data = cached(exam_key(exam.id), lambda: exam_json(exam, details=False), ttl=CATALOG_TTL)
    booking = booking_rules.active_booking_for(current_user.id, exam.id)
    return jsonify(
        examination=data,
        slots=schedule(exam) if data["bookable"] else [],
        my_booking=student_booking_json(booking) if booking else None,
        my_waitlist={str(e.slot_id): booking_rules.waitlist_position(e) for e in my_waitlist(exam.id)},
        block_reason=None if data["bookable"] else "Booking is not open for this examination.",
    )


@student_api.post("/slots/<int:slot_id>/book")
def book(slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None or slot.examination.status == "draft":
        raise not_found("Slot")
    booking = booking_rules.book_slot(current_user, slot)
    invalidate_exam(slot.examination_id)
    queue_task(send_booking_email, booking.id, "booked")
    return jsonify(
        message=f"Booked {slot.examination.name} on {slot.exam_date:%d %b %Y} at {slot.start_time:%H:%M}.",
        booking=student_booking_json(booking),
    ), 201


@student_api.get("/bookings")
def bookings():
    upcoming, history = my_bookings()
    return jsonify(
        upcoming=[student_booking_json(b) for b in upcoming],
        history=[student_booking_json(b) for b in history],
        waitlist=[
            {"slot": slot_json(e.slot, student_view=True), "position": booking_rules.waitlist_position(e)}
            for e in my_waitlist() if not slot_has_started(e.slot)
        ],
    )


@student_api.post("/slots/<int:slot_id>/waitlist")
def join_waitlist(slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None or slot.examination.status == "draft":
        raise not_found("Slot")
    entry = booking_rules.join_waitlist(current_user, slot)
    invalidate_exam(slot.examination_id)
    position = booking_rules.waitlist_position(entry)
    return jsonify(
        message=f"You are number {position} on the waitlist. If a seat opens, you will be booked automatically.",
        position=position,
    ), 201


@student_api.delete("/slots/<int:slot_id>/waitlist")
def leave_waitlist(slot_id):
    invalidate_exam(booking_rules.leave_waitlist(current_user, slot_id))
    return jsonify(message="You have left the waitlist.")


@student_api.post("/bookings/<int:booking_id>/cancel")
def cancel(booking_id):
    # Filtering by student_id means another student's booking is simply "not found".
    booking = Booking.query.filter_by(id=booking_id, student_id=current_user.id).first()
    if booking is None:
        raise not_found("Booking")
    booking_rules.cancel_booking(booking)
    queue_waitlist_emails(booking_rules.fill_from_waitlist(booking.slot))
    invalidate_exam(booking.examination_id)
    queue_task(send_booking_email, booking.id, "cancelled")
    return jsonify(
        message=f"Your booking for {booking.slot.examination.name} has been cancelled. The seat is free again.",
        booking=student_booking_json(booking),
    )


@student_api.get("/results")
def results():
    rows = published_results_query(current_user.id).order_by(Evaluation.published_at.desc(), Evaluation.id.desc())
    return jsonify(results=[result_json(r) for r in rows])


def my_result(evaluation_id):
    # Someone else's, unpublished and unknown results all look the same: 404.
    evaluation = published_results_query(current_user.id).filter(Evaluation.id == evaluation_id).first()
    if evaluation is None:
        raise not_found("Result")
    return evaluation


@student_api.get("/results/<int:evaluation_id>")
def result(evaluation_id):
    return jsonify(result=result_json(my_result(evaluation_id), scores=True))


def export_json(job):
    return {
        "id": job.id,
        "status": job.status,
        "row_count": job.row_count,
        "error": job.error,
        "created_at": job.created_at.isoformat(),
        "ready": job.status == "done",
    }


@student_api.post("/exports")
def start_export():
    # A job the worker never finished (worker stopped mid-way) must not block new exports forever.
    ExportJob.query.filter(
        ExportJob.user_id == current_user.id, ExportJob.status.in_(("pending", "running")),
        ExportJob.created_at < utcnow() - STALE_EXPORT_AFTER,
    ).update({"status": "failed", "error": "The background worker did not finish this export.",
              "finished_at": utcnow()}, synchronize_session=False)
    db.session.commit()
    running = ExportJob.query.filter(
        ExportJob.user_id == current_user.id, ExportJob.status.in_(("pending", "running"))
    ).first()
    if running is not None:
        return jsonify(message="An export is already in progress.", export=export_json(running)), 202
    job = ExportJob(user_id=current_user.id)
    db.session.add(job)
    db.session.commit()
    task_id = queue_task(export_history_csv, job.id)
    db.session.refresh(job)
    if task_id is None:
        job.status = "failed"
        job.error = "The background worker is not reachable."
        job.finished_at = utcnow()
        db.session.commit()
        raise ApiError("The export could not be started because the background worker is not reachable.", 503)
    if job.task_id is None:
        job.task_id = task_id
        db.session.commit()
    return jsonify(message="Export started. You will be alerted when the CSV is ready.", export=export_json(job)), 202


@student_api.get("/exports/<int:job_id>")
def export_status(job_id):
    job = ExportJob.query.filter_by(id=job_id, user_id=current_user.id).first()
    if job is None:
        raise not_found("Export")
    return jsonify(export=export_json(job))


@student_api.get("/exports/<int:job_id>/download")
def export_download(job_id):
    job = ExportJob.query.filter_by(id=job_id, user_id=current_user.id, status="done").first()
    if job is None or not job.file_name:
        raise not_found("Export")
    path = os.path.join(current_app.instance_path, "exports", job.file_name)
    if not os.path.exists(path):
        raise not_found("Export file")
    return send_file(path, mimetype="text/csv", as_attachment=True, download_name="examination_history.csv")
