"""Admin API: courses, examinations, rubrics, people, slots, bookings, results, reports."""

import csv
import io
import logging
import secrets
from datetime import date, timedelta

from flask import Blueprint, current_app, jsonify, request
from flask_jwt_extended import current_user
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from backend.api.auth import read_new_password, read_profile
from backend.api.serializers import (
    booking_json,
    course_json,
    criterion_json,
    evaluation_json,
    exam_json,
    slot_json,
    user_brief,
    user_json,
)
from backend.auth import role_required
from backend.cache import (
    CHARTS_KEY,
    STATS_KEY,
    cached,
    get_cache,
    invalidate_exam,
    invalidate_stats,
)
from backend.models import (
    BOOKING_BOOKED,
    BOOKING_CANCELLED,
    BOOKING_COMPLETED,
    BOOKING_STATUSES,
    COURSE_STATUSES,
    EXAM_STATUSES,
    EXAM_TYPES,
    ROLE_EXAMINER,
    ROLE_STUDENT,
    SLOT_STATUSES,
    AuditLog,
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
    db,
)
from backend.services import bookings as booking_rules
from backend.services import evaluations as evaluation_rules
from backend.services import slots as slot_rules
from backend.services.windows import apply_status, status_change_block_reason
from backend.tasks import (
    monthly_report_html,
    previous_month,
    queue_task,
    queue_waitlist_emails,
    send_booking_email,
    send_daily_reminders,
    send_monthly_report,
    send_result_emails,
    send_slot_change_emails,
    send_welcome_emails,
)
from backend.utils import (
    ApiError,
    Payload,
    commit_or_error,
    field_error,
    id_arg,
    iso_local,
    like,
    local_date_sql,
    local_midnight_utc,
    not_found,
    now_local,
    phone_taken,
    query_text,
)

admin_api = Blueprint("admin", __name__)
log = logging.getLogger(__name__)


@admin_api.before_request
@role_required("admin")
def _admin_only():
    """Every route in this blueprint is Admin-only."""


@admin_api.after_request
def _record_activity(response):
    """The activity log: every successful change, described by the message the Admin saw."""
    if request.method != "GET" and response.status_code < 300:
        body = response.get_json(silent=True) or {}
        db.session.add(AuditLog(
            actor_id=current_user.id, action=request.endpoint.rsplit(".", 1)[-1].replace("_", " "),
            path=request.path, details=(body.get("message") or "")[:500],
        ))
        try:
            db.session.commit()
        except SQLAlchemyError as exc:  # the change itself is already saved; never fail it over the log
            db.session.rollback()
            log.warning("Activity log entry not saved: %s", exc)
    return response


def get_or_404(model, ident, what):
    obj = db.session.get(model, ident)
    if obj is None:
        raise not_found(what)
    return obj


def page_args(default_limit=100):
    try:
        limit = int(request.args.get("limit", default_limit))
    except ValueError:
        limit = default_limit
    return max(1, min(limit, 500))


def build_stats():
    return {
        "courses": Course.query.count(),
        "active_courses": Course.query.filter_by(status="active").count(),
        "examinations": Examination.query.count(),
        "examinations_by_status": {
            status: Examination.query.filter_by(status=status).count() for status in EXAM_STATUSES
        },
        "students": User.query.filter_by(role=ROLE_STUDENT).count(),
        "examiners": User.query.filter_by(role=ROLE_EXAMINER).count(),
        "slots": ExaminationSlot.query.filter(ExaminationSlot.status != "cancelled").count(),
        "bookings": Booking.query.filter(Booking.status != BOOKING_CANCELLED).count(),
        "completed_bookings": Booking.query.filter_by(status=BOOKING_COMPLETED).count(),
        "pending_evaluations": evaluation_rules.pending_evaluations_query().count(),
        "published_results": Evaluation.query.filter_by(status="published").count(),
    }


@admin_api.get("/stats")
def stats():
    data = cached(STATS_KEY, build_stats, ttl=current_app.config["CACHE_STATS_TTL"])
    cache = get_cache()
    return jsonify(stats=data, cache={"up": cache.is_up(), "hits": cache.hits, "misses": cache.misses})


def build_charts():
    today = now_local().date()
    start = today - timedelta(days=29)
    booked_on = local_date_sql(Booking.booked_at)
    per_day = dict(
        db.session.query(booked_on, func.count(Booking.id))
        .filter(Booking.booked_at >= local_midnight_utc(start))
        .group_by(booked_on)
        .all()
    )
    days = [start + timedelta(days=i) for i in range(30)]

    popular = (
        db.session.query(Examination.name, Course.code, func.count(Booking.id))
        .join(Course, Examination.course_id == Course.id)
        .join(Booking, Booking.examination_id == Examination.id)
        .filter(Booking.status != BOOKING_CANCELLED)
        .group_by(Examination.id, Course.id)  # Postgres needs every selected table grouped
        .order_by(func.count(Booking.id).desc())
        .limit(8)
        .all()
    )

    booked_per_examiner = dict(
        db.session.query(ExaminationSlot.examiner_id, func.count(Booking.id))
        .join(Booking, Booking.slot_id == ExaminationSlot.id)
        .filter(Booking.status != BOOKING_CANCELLED)
        .group_by(ExaminationSlot.examiner_id)
        .all()
    )
    evaluated_per_examiner = dict(
        db.session.query(Evaluation.examiner_id, func.count(Evaluation.id))
        .filter(Evaluation.status != "draft")
        .group_by(Evaluation.examiner_id)
        .all()
    )
    examiners = User.query.filter_by(role=ROLE_EXAMINER).order_by(User.name).all()
    workload = sorted(
        (
            {"name": e.name, "booked": booked_per_examiner.get(e.id, 0), "evaluated": evaluated_per_examiner.get(e.id, 0)}
            for e in examiners
        ),
        key=lambda row: -row["booked"],
    )[:10]

    status_counts = dict(db.session.query(Booking.status, func.count(Booking.id)).group_by(Booking.status).all())
    return {
        "booking_trend": {
            "labels": [d.strftime("%d %b") for d in days],
            "values": [per_day.get(d.isoformat(), 0) for d in days],
        },
        "popular_exams": {
            "labels": [f"{name} ({code})" for name, code, _ in popular],
            "values": [count for _, _, count in popular],
        },
        "examiner_workload": {
            "labels": [row["name"] for row in workload],
            "booked": [row["booked"] for row in workload],
            "evaluated": [row["evaluated"] for row in workload],
        },
        "booking_status": {
            "labels": [s.capitalize() for s in BOOKING_STATUSES],
            "values": [status_counts.get(s, 0) for s in BOOKING_STATUSES],
        },
    }


@admin_api.get("/charts")
def charts():
    return jsonify(cached(CHARTS_KEY, build_charts, ttl=current_app.config["CACHE_STATS_TTL"]))


def read_course(payload):
    values = {
        "code": payload.text("code", required=True, max_len=20, pattern=r"^[A-Za-z0-9_-]+$",
                             message="Use letters, digits, - or _ only."),
        "name": payload.text("name", required=True, max_len=200),
        "description": payload.text("description", max_len=2000),
        "status": payload.choice("status", COURSE_STATUSES, default="active"),
    }
    payload.raise_if_errors()
    values["code"] = values["code"].upper()
    return values


def save_course(course, values):
    # Check before assigning, so autoflush cannot hit the unique constraint first.
    duplicate = Course.query.filter(Course.code == values["code"], Course.id != course.id).first()
    if duplicate is not None:
        raise field_error("code", f"Course code {values['code']} is already in use.", 409)
    for name, value in values.items():
        setattr(course, name, value)
    try:
        db.session.add(course)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise field_error("code", f"Course code {values['code']} is already in use.", 409)
    invalidate_exam()
    return course


@admin_api.get("/courses")
def list_courses():
    query = Course.query
    q = query_text(request.args)
    if q:
        query = query.filter(or_(Course.code.ilike(like(q), escape="\\"), Course.name.ilike(like(q), escape="\\")))
    status = request.args.get("status")
    if status in COURSE_STATUSES:
        query = query.filter_by(status=status)
    return jsonify(courses=[course_json(c) for c in query.order_by(Course.code).all()])


@admin_api.post("/courses")
def create_course():
    course = save_course(Course(), read_course(Payload(request.get_json(silent=True))))
    return jsonify(message=f"Course {course.code} created.", course=course_json(course)), 201


@admin_api.get("/courses/<int:course_id>")
def get_course(course_id):
    course = get_or_404(Course, course_id, "Course")
    exams = sorted(course.examinations, key=lambda e: (e.created_at, e.id))
    return jsonify(course=course_json(course), examinations=[exam_json(e, details=False) for e in exams])


@admin_api.put("/courses/<int:course_id>")
def update_course(course_id):
    course = get_or_404(Course, course_id, "Course")
    save_course(course, read_course(Payload(request.get_json(silent=True))))
    return jsonify(message=f"Course {course.code} updated.", course=course_json(course))


@admin_api.delete("/courses/<int:course_id>")
def delete_course(course_id):
    course = get_or_404(Course, course_id, "Course")
    if course.examinations:
        raise ApiError("This course has examinations. Archive it instead to keep their history.", 409)
    code = course.code
    db.session.delete(course)
    db.session.commit()
    invalidate_stats()
    return jsonify(message=f"Course {code} deleted.")


WINDOW_FIELDS = ("slot_creation_start", "slot_creation_end", "booking_start", "booking_end")
# Once marking has started, these fields are fixed so existing bookings and
# evaluation totals stay valid.
DEFAULT_CRITERION = "Overall performance"
FIELDS_LOCKED_BY_EVALUATIONS = ("course_id", "duration_minutes", "maximum_marks", "booking_start", "booking_end")


def read_examination(payload):
    values = {
        "course_id": payload.number("course_id", required=True, integer=True),
        "name": payload.text("name", required=True, max_len=200),
        "exam_type": payload.choice("exam_type", EXAM_TYPES, required=True),
        "duration_minutes": payload.number("duration_minutes", required=True, integer=True, min_value=1,
                                           max_value=24 * 60),
        "maximum_marks": payload.number("maximum_marks", required=True, positive=True, max_value=10000),
        "instructions": payload.text("instructions", max_len=4000),
    }
    for name in WINDOW_FIELDS:
        values[name] = payload.local_datetime(name)
    payload.raise_if_errors()

    windows = [
        ("Slot creation", "slot_creation_start", "slot_creation_end"),
        ("Booking", "booking_start", "booking_end"),
    ]
    for label, start, end in windows:
        if bool(values[start]) != bool(values[end]):
            payload.error(end, f"{label} window needs both an opening and a closing time.")
        elif values[start] and values[end] <= values[start]:
            payload.error(end, f"{label} must close after it opens.")
    if not payload.errors and values["booking_start"] and values["slot_creation_end"]:
        if values["booking_start"] < values["slot_creation_end"]:
            payload.error("booking_start", "Booking cannot open before slot creation closes.")
    payload.raise_if_errors()
    return values


def save_examination(exam, values):
    if exam.results_published:
        raise ApiError("Results are published, so this examination can no longer be edited.", 409)
    locked = exam.id is not None and evaluation_rules.exam_has_evaluations(exam)
    if locked:
        changed = {}
        for name in FIELDS_LOCKED_BY_EVALUATIONS:
            old = getattr(exam, name)
            if name in WINDOW_FIELDS and old is not None:
                old = old.replace(second=0, microsecond=0)
            if values[name] != old:
                changed[name] = "This cannot be changed once evaluations have started."
        if changed:
            raise ApiError("Some fields are locked because evaluations have started.", 409, changed)

    course = db.session.get(Course, values["course_id"])
    # New examinations may only use active courses; an existing one may keep its course.
    if course is None or (course.status != "active" and course.id != exam.course_id):
        raise field_error("course_id", "Choose an active course.")

    # The status must still fit the (possibly edited) timeline.
    for name, value in values.items():
        setattr(exam, name, value)
    if exam.id is None:
        exam.status = "draft"
        # A ready-to-use rubric; the Admin can edit or replace it.
        exam.rubric_criteria.append(RubricCriterion(
            criterion_name=DEFAULT_CRITERION, maximum_marks=exam.maximum_marks, weightage=100,
            description="Default criterion; edit or replace it.",
        ))
    reason = status_change_block_reason(exam, exam.status)
    if reason:
        db.session.rollback()
        raise field_error("status", f"The current status no longer fits: {reason}")
    db.session.add(exam)
    commit_or_error("Could not save the examination")
    invalidate_exam(exam.id)
    return exam


def filtered_examinations(args):
    query = Examination.query.join(Course)
    q = query_text(args)
    if q:
        pattern = like(q)
        query = query.filter(
            or_(
                Examination.name.ilike(pattern, escape="\\"),
                Course.code.ilike(pattern, escape="\\"),
                Course.name.ilike(pattern, escape="\\"),
            )
        )
    if args.get("status") in EXAM_STATUSES:
        query = query.filter(Examination.status == args["status"])
    if args.get("exam_type") in EXAM_TYPES:
        query = query.filter(Examination.exam_type == args["exam_type"])
    if id_arg(args, "course_id") is not None:
        query = query.filter(Examination.course_id == id_arg(args, "course_id"))
    return query


@admin_api.get("/examinations")
def list_examinations():
    exams = filtered_examinations(request.args).order_by(Course.code, Examination.created_at, Examination.id).all()
    return jsonify(examinations=[exam_json(e) for e in exams])


@admin_api.post("/examinations")
def create_examination():
    exam = save_examination(Examination(), read_examination(Payload(request.get_json(silent=True))))
    return jsonify(message=f"Examination {exam.name} created.", examination=exam_json(exam)), 201


@admin_api.get("/examinations/<int:exam_id>")
def get_examination(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    assigned = sorted(exam.examiner_assignments, key=lambda a: a.examiner.name.lower())
    slot_counts = dict(
        db.session.query(ExaminationSlot.examiner_id, func.count(ExaminationSlot.id))
        .filter(ExaminationSlot.examination_id == exam.id)
        .group_by(ExaminationSlot.examiner_id)
        .all()
    )
    assigned_ids = {a.examiner_id for a in assigned}
    available = [
        u for u in User.query.filter_by(role=ROLE_EXAMINER, is_active=True).order_by(User.name)
        if u.id not in assigned_ids
    ]
    return jsonify(
        examination=exam_json(exam),
        criteria=evaluation_rules.cached_rubric(exam)["criteria"],
        rubric_locked=evaluation_rules.rubric_locked(exam),
        examiners=[dict(user_json(a.examiner), slot_count=slot_counts.get(a.examiner_id, 0)) for a in assigned],
        available_examiners=[user_json(u) for u in available],
    )


@admin_api.put("/examinations/<int:exam_id>")
def update_examination(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    save_examination(exam, read_examination(Payload(request.get_json(silent=True))))
    return jsonify(message=f"Examination {exam.name} updated.", examination=exam_json(exam))


@admin_api.delete("/examinations/<int:exam_id>")
def delete_examination(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    if exam.slots:
        raise ApiError("This examination already has slots, so it cannot be deleted. Close it instead.", 409)
    name = exam.name
    db.session.delete(exam)  # rubric criteria and assignments go with it
    db.session.commit()
    invalidate_exam(exam_id)
    return jsonify(message=f"Examination {name} deleted.")


@admin_api.patch("/examinations/<int:exam_id>/status")
def change_status(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    payload = Payload(request.get_json(silent=True))
    status = payload.choice("status", EXAM_STATUSES, required=True)
    payload.raise_if_errors()
    apply_status(exam, status)
    commit_or_error("Could not change the status")
    invalidate_exam(exam.id)
    return jsonify(message=f"{exam.name} is now {exam_json(exam)['status_label']}.", examination=exam_json(exam))


def read_criterion(payload):
    values = {
        "criterion_name": payload.text("criterion_name", required=True, max_len=200),
        "maximum_marks": payload.number("maximum_marks", required=True, positive=True, max_value=10000),
        "weightage": payload.number("weightage", required=True, positive=True, max_value=100),
        "description": payload.text("description", max_len=2000),
    }
    payload.raise_if_errors()
    return values


@admin_api.get("/examinations/<int:exam_id>/rubric")
def get_rubric(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    return jsonify(**evaluation_rules.cached_rubric(exam), locked=evaluation_rules.rubric_locked(exam))


@admin_api.post("/examinations/<int:exam_id>/rubric")
def create_criterion(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    criterion = evaluation_rules.save_criterion(exam, RubricCriterion(), read_criterion(Payload(request.get_json(silent=True))))
    invalidate_exam(exam.id)
    return jsonify(message=f"Criterion {criterion.criterion_name} added.", criterion=criterion_json(criterion)), 201


@admin_api.put("/rubric/<int:criterion_id>")
def update_criterion(criterion_id):
    criterion = get_or_404(RubricCriterion, criterion_id, "Criterion")
    evaluation_rules.save_criterion(criterion.examination, criterion, read_criterion(Payload(request.get_json(silent=True))))
    invalidate_exam(criterion.examination_id)
    return jsonify(message=f"Criterion {criterion.criterion_name} updated.", criterion=criterion_json(criterion))


@admin_api.delete("/rubric/<int:criterion_id>")
def delete_criterion(criterion_id):
    criterion = get_or_404(RubricCriterion, criterion_id, "Criterion")
    exam_id, name = criterion.examination_id, criterion.criterion_name
    evaluation_rules.delete_criterion(criterion)
    invalidate_exam(exam_id)
    return jsonify(message=f"Criterion {name} deleted.")


@admin_api.post("/examinations/<int:exam_id>/examiners")
def assign_examiner(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    payload = Payload(request.get_json(silent=True))
    examiner_id = payload.number("examiner_id", required=True, integer=True)
    payload.raise_if_errors()
    examiner = db.session.get(User, examiner_id)
    if not slot_rules.usable_examiner(examiner):
        raise field_error("examiner_id", "Choose an active examiner.")
    if slot_rules.is_assigned(exam, examiner):
        raise ApiError(f"{examiner.name} is already assigned to this examination.", 409)
    try:
        db.session.add(ExaminerAssignment(examination=exam, examiner=examiner))
        db.session.commit()
    except IntegrityError:
        # Another request assigned them at the same moment.
        db.session.rollback()
        raise ApiError(f"{examiner.name} is already assigned to this examination.", 409)
    invalidate_exam(exam.id)
    return jsonify(message=f"{examiner.name} assigned to {exam.name}."), 201


@admin_api.delete("/examinations/<int:exam_id>/examiners/<int:user_id>")
def unassign_examiner(exam_id, user_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    assignment = ExaminerAssignment.query.filter_by(examination_id=exam.id, examiner_id=user_id).first()
    if assignment is None:
        raise not_found("Assignment")
    # Slots (even cancelled ones) are history, so they keep the assignment in place.
    slot_count = ExaminationSlot.query.filter_by(examination_id=exam.id, examiner_id=user_id).count()
    if slot_count:
        raise ApiError(
            f"{assignment.examiner.name} has {slot_count} slot(s) for this examination and cannot be unassigned.",
            409,
        )
    name = assignment.examiner.name
    db.session.delete(assignment)
    db.session.commit()
    invalidate_exam(exam.id)
    return jsonify(message=f"{name} unassigned from {exam.name}.")


def people_query(role, args):
    query = User.query.filter_by(role=role)
    q = query_text(args)
    if q:
        pattern = like(q)
        query = query.filter(
            or_(
                User.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                User.department.ilike(pattern, escape="\\"),
                User.phone.ilike(pattern, escape="\\"),
            )
        )
    if args.get("active") in ("true", "false"):
        query = query.filter(User.is_active.is_(args["active"] == "true"))
    return query.order_by(User.name, User.id)


def read_examiner(payload, creating):
    values = {
        "name": payload.text("name", required=True, max_len=120),
        "email": payload.email("email"),
        "phone": payload.phone(),
        "department": payload.text("department", max_len=120),
        "designation": payload.text("designation", max_len=120),
    }
    password = None
    if creating or payload.data.get("password"):
        password = read_new_password(payload)
    payload.raise_if_errors()
    return values, password


def active_booking_count_for_examiner(examiner):
    """Non-cancelled (booked or completed) bookings in this examiner's slots."""
    return (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(ExaminationSlot.examiner_id == examiner.id, Booking.status == BOOKING_BOOKED)
        .count()
    )


def examiner_json(examiner):
    data = user_json(examiner)
    data["assigned_exams"] = len(examiner.examiner_assignments)
    data["slot_count"] = sum(1 for s in examiner.slots if s.status != "cancelled")
    data["active_bookings"] = active_booking_count_for_examiner(examiner)
    return data


@admin_api.get("/examiners")
def list_examiners():
    examiners = people_query(ROLE_EXAMINER, request.args).limit(page_args()).all()
    return jsonify(examiners=[examiner_json(e) for e in examiners])


@admin_api.post("/examiners")
def create_examiner():
    values, password = read_examiner(Payload(request.get_json(silent=True)), creating=True)
    if User.query.filter_by(email=values["email"]).first() is not None:
        raise field_error("email", "An account with this email already exists.", 409)
    if phone_taken(values["phone"]):
        raise field_error("phone", "This phone number is already used by another account.", 409)
    examiner = User(role=ROLE_EXAMINER, password=password, **values)
    db.session.add(examiner)
    commit_or_error("Could not create the examiner")
    invalidate_stats()
    return jsonify(message=f"Examiner {examiner.name} added. They can log in now.", examiner=examiner_json(examiner)), 201


def get_person(user_id, role):
    user = db.session.get(User, user_id)
    if user is None or user.role != role:
        raise not_found("Examiner" if role == ROLE_EXAMINER else "Student")
    return user


@admin_api.get("/examiners/<int:user_id>")
def get_examiner(user_id):
    examiner = get_person(user_id, ROLE_EXAMINER)
    slots = sorted(examiner.slots, key=lambda s: (s.exam_date, s.start_time), reverse=True)
    exams = [a.examination for a in examiner.examiner_assignments]
    return jsonify(
        examiner=examiner_json(examiner),
        examinations=[exam_json(e, details=False) for e in exams],
        slots=[slot_json(s) for s in slots],
    )


@admin_api.put("/examiners/<int:user_id>")
def update_examiner(user_id):
    examiner = get_person(user_id, ROLE_EXAMINER)
    values, password = read_examiner(Payload(request.get_json(silent=True)), creating=False)
    duplicate = User.query.filter(User.email == values["email"], User.id != examiner.id).first()
    if duplicate is not None:
        raise field_error("email", "An account with this email already exists.", 409)
    if phone_taken(values["phone"], exclude_user_id=examiner.id):
        raise field_error("phone", "This phone number is already used by another account.", 409)
    for name, value in values.items():
        setattr(examiner, name, value)
    if password:
        examiner.set_password(password)
    commit_or_error("Could not update the examiner")
    invalidate_exam()
    return jsonify(message=f"Examiner {examiner.name} updated.", examiner=examiner_json(examiner))


def set_active(user, active):
    payload_name = "examiner" if user.role == ROLE_EXAMINER else "student"
    if user.is_active == active:
        raise ApiError(f"{user.name} is already {'active' if active else 'deactivated'}.", 409)
    if not active and user.role == ROLE_EXAMINER:
        # Deactivating would hide their slots, leaving booked students without an examiner.
        blocking = active_booking_count_for_examiner(user)
        if blocking:
            raise ApiError(
                f"{user.name} has {blocking} active booking(s). Reassign their slots before deactivating.", 409
            )
    user.is_active = active
    db.session.commit()
    invalidate_exam()
    return jsonify(message=f"{user.name} has been {'activated' if active else 'deactivated'}.",
                   **{payload_name: user_json(user)})


@admin_api.patch("/examiners/<int:user_id>/active")
def examiner_active(user_id):
    return set_active(get_person(user_id, ROLE_EXAMINER), Payload(request.get_json(silent=True)).boolean("active"))


@admin_api.get("/students")
def list_students():
    students = people_query(ROLE_STUDENT, request.args).limit(page_args()).all()
    counts = dict(
        db.session.query(Booking.student_id, func.count(Booking.id))
        .filter(Booking.status != BOOKING_CANCELLED)
        .group_by(Booking.student_id)
        .all()
    )
    return jsonify(students=[dict(user_json(s), bookings=counts.get(s.id, 0)) for s in students])


@admin_api.get("/students/<int:user_id>")
def get_student(user_id):
    student = get_person(user_id, ROLE_STUDENT)
    bookings = sorted(student.bookings, key=lambda b: b.booked_at, reverse=True)
    return jsonify(student=user_json(student), bookings=[booking_json(b, evaluation=True) for b in bookings])


MAX_IMPORT_ROWS = 500


@admin_api.post("/students/import")
def import_students():
    """Create student accounts from CSV text (name, email, phone, department): every row, or none."""
    text_value = (request.get_json(silent=True) or {}).get("csv")
    if not isinstance(text_value, str) or not text_value.strip():
        raise field_error("csv", "Choose a CSV file.")
    reader = csv.DictReader(io.StringIO(text_value.lstrip("﻿")))  # Excel adds a byte-order mark
    columns = {(c or "").strip().lower(): c for c in reader.fieldnames or []}
    if not {"name", "email"} <= columns.keys():
        raise ApiError("The CSV needs a header row with at least name and email columns.")

    rows, problems, emails, phones = [], [], set(), set()
    for number, raw in enumerate(reader, start=2):  # the header is row 1
        if len(rows) + len(problems) >= MAX_IMPORT_ROWS:
            raise ApiError(f"At most {MAX_IMPORT_ROWS} students can be imported at once.")
        payload = Payload({key: raw.get(original) for key, original in columns.items()})
        fields, email = read_profile(payload), payload.email("email")
        if email in emails:
            payload.error("email", "This email appears twice in the file.")
        elif email and User.query.filter_by(email=email).first() is not None:
            payload.error("email", "An account with this email already exists.")
        if fields["phone"] in phones:
            payload.error("phone", "This phone number appears twice in the file.")
        elif phone_taken(fields["phone"]):
            payload.error("phone", "This phone number is already used by another account.")
        emails.add(email)
        if fields["phone"]:
            phones.add(fields["phone"])
        if payload.errors:
            problems.append({"row": number, "errors": payload.errors})
        else:
            rows.append(dict(fields, email=email))
    if problems:
        return jsonify(error=f"{len(problems)} row(s) need fixing, so no students were imported.", rows=problems), 400
    if not rows:
        raise ApiError("The CSV has no student rows.")

    # A random password nobody knows; the welcome email job replaces it with one it sends.
    students = [User(role=ROLE_STUDENT, password=secrets.token_urlsafe(16), **row) for row in rows]
    db.session.add_all(students)
    commit_or_error("Could not import the students")
    ids = [s.id for s in students]
    message = f"{len(ids)} student(s) imported. Each was emailed a temporary password."
    if queue_task(send_welcome_emails, ids) is None:
        failed = len(ids) - send_welcome_emails(ids)  # no worker: send them now so the students can still log in
        if failed:
            message = f"{len(ids)} student(s) imported, but {failed} welcome email(s) could not be sent."
    invalidate_stats()
    return jsonify(message=message, created=len(ids)), 201


@admin_api.patch("/students/<int:user_id>/active")
def student_active(user_id):
    return set_active(get_person(user_id, ROLE_STUDENT), Payload(request.get_json(silent=True)).boolean("active"))


@admin_api.get("/slots")
def list_slots():
    query = ExaminationSlot.query.join(Examination).join(Course).join(User, ExaminationSlot.examiner_id == User.id)
    args = request.args
    if id_arg(args, "exam_id") is not None:
        query = query.filter(ExaminationSlot.examination_id == id_arg(args, "exam_id"))
    if id_arg(args, "examiner_id") is not None:
        query = query.filter(ExaminationSlot.examiner_id == id_arg(args, "examiner_id"))
    if args.get("status") in SLOT_STATUSES:
        query = query.filter(ExaminationSlot.status == args["status"])
    if args.get("date"):
        try:
            query = query.filter(ExaminationSlot.exam_date == date.fromisoformat(args["date"]))
        except ValueError:
            raise field_error("date", "Enter a valid date.")
    q = query_text(args)
    if q:
        pattern = like(q)
        query = query.filter(
            or_(
                Examination.name.ilike(pattern, escape="\\"),
                Course.code.ilike(pattern, escape="\\"),
                User.name.ilike(pattern, escape="\\"),
            )
        )
    slots = query.order_by(ExaminationSlot.exam_date.desc(), ExaminationSlot.start_time).limit(page_args(200)).all()
    return jsonify(slots=[slot_json(s) for s in slots])


@admin_api.get("/slots/<int:slot_id>")
def get_slot(slot_id):
    slot = get_or_404(ExaminationSlot, slot_id, "Slot")
    bookings = [b for b in slot.bookings if b.status != BOOKING_CANCELLED]
    examiners = [a.examiner for a in slot.examination.examiner_assignments if a.examiner.is_active]
    return jsonify(
        slot=slot_json(slot),
        bookings=[booking_json(b) for b in bookings],
        examiners=[user_json(e) for e in examiners],
    )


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


@admin_api.put("/slots/<int:slot_id>")
def reschedule_slot(slot_id):
    """Exceptional reschedule: the Admin may move a slot even after students booked it."""
    slot = get_or_404(ExaminationSlot, slot_id, "Slot")
    if slot.status in slot_rules.CLOSED_SLOT_STATUSES:
        raise ApiError(f"{slot.status.capitalize()} slots cannot be changed.", 409)
    before = (slot.exam_date, slot.start_time, slot.end_time)
    slot_rules.save_slot(slot.examination, slot, slot.examiner_id, read_slot(Payload(request.get_json(silent=True))),
                         admin=True)
    if before != (slot.exam_date, slot.start_time, slot.end_time):
        queue_task(send_slot_change_emails, slot.id)
    queue_waitlist_emails(booking_rules.fill_from_waitlist(slot))  # a larger capacity frees seats
    invalidate_exam(slot.examination_id)
    return jsonify(message="Slot updated. Booked students will be notified of any time change.", slot=slot_json(slot))


@admin_api.delete("/slots/<int:slot_id>")
def remove_slot(slot_id):
    slot = get_or_404(ExaminationSlot, slot_id, "Slot")
    exam_id = slot.examination_id
    outcome = slot_rules.remove_slot(slot)
    invalidate_exam(exam_id)
    return jsonify(message="Slot deleted." if outcome == "deleted" else "Slot cancelled.", outcome=outcome)


@admin_api.post("/slots/<int:slot_id>/reassign")
def reassign_slot(slot_id):
    slot = get_or_404(ExaminationSlot, slot_id, "Slot")
    payload = Payload(request.get_json(silent=True))
    examiner_id = payload.number("examiner_id", required=True, integer=True)
    payload.raise_if_errors()
    examiner = db.session.get(User, examiner_id)
    slot_rules.reassign_slot(slot, examiner)
    invalidate_exam(slot.examination_id)
    queue_task(send_slot_change_emails, slot.id)
    return jsonify(message=f"Slot reassigned to {examiner.name}.", slot=slot_json(slot))


@admin_api.get("/bookings")
def list_bookings():
    student = db.aliased(User)
    examiner = db.aliased(User)
    query = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .join(Examination, Booking.examination_id == Examination.id)
        .join(Course, Examination.course_id == Course.id)
        .join(student, Booking.student_id == student.id)
        .join(examiner, ExaminationSlot.examiner_id == examiner.id)
    )
    args = request.args
    if args.get("status") in BOOKING_STATUSES:
        query = query.filter(Booking.status == args["status"])
    if id_arg(args, "exam_id") is not None:
        query = query.filter(Booking.examination_id == id_arg(args, "exam_id"))
    if id_arg(args, "slot_id") is not None:
        query = query.filter(Booking.slot_id == id_arg(args, "slot_id"))
    q = query_text(args)
    if q:
        pattern = like(q)
        filters = [
            student.name.ilike(pattern, escape="\\"),
            student.email.ilike(pattern, escape="\\"),
            examiner.name.ilike(pattern, escape="\\"),
            Examination.name.ilike(pattern, escape="\\"),
            Course.code.ilike(pattern, escape="\\"),
        ]
        query = query.filter(or_(*filters))
    bookings = query.order_by(Booking.booked_at.desc(), Booking.id.desc()).limit(page_args(200)).all()
    return jsonify(bookings=[booking_json(b) for b in bookings])


@admin_api.get("/bookings/<int:booking_id>")
def get_booking(booking_id):
    booking = get_or_404(Booking, booking_id, "Booking")
    # Slots the booking could move to: same examination, still open.
    options = (
        ExaminationSlot.query.filter(
            ExaminationSlot.examination_id == booking.examination_id,
            ExaminationSlot.id != booking.slot_id,
        )
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)
        .all()
    )
    options = [s for s in options if booking_rules.slot_unavailable_reason(s) is None]
    return jsonify(booking=booking_json(booking, evaluation=True), reschedule_options=[slot_json(s) for s in options])


@admin_api.post("/bookings/<int:booking_id>/reschedule")
def reschedule_booking(booking_id):
    booking = get_or_404(Booking, booking_id, "Booking")
    payload = Payload(request.get_json(silent=True))
    slot_id = payload.number("slot_id", required=True, integer=True)
    payload.raise_if_errors()
    old_exam_id = booking.examination_id
    booking_rules.reschedule_booking(booking, db.session.get(ExaminationSlot, slot_id))
    queue_waitlist_emails(booking_rules.fill_from_waitlist(db.session.get(ExaminationSlot, booking.rescheduled_from_slot_id)))
    invalidate_exam(old_exam_id)
    queue_task(send_booking_email, booking.id, "rescheduled")
    return jsonify(message=f"Booking moved to the {booking.slot.exam_date:%d %b} {booking.slot.start_time:%H:%M} slot "
                           f"with {booking.slot.examiner.name}.", booking=booking_json(booking))


@admin_api.post("/bookings/<int:booking_id>/cancel")
def admin_cancel_booking(booking_id):
    booking = get_or_404(Booking, booking_id, "Booking")
    if booking.status != BOOKING_BOOKED:
        raise ApiError("Only active (booked) bookings can be cancelled.", 409)
    if booking.evaluation is not None:
        raise ApiError("This student's evaluation has already started, so the booking cannot be cancelled.", 409)
    booking_rules.cancel_booking(booking, check_rules=False)
    queue_waitlist_emails(booking_rules.fill_from_waitlist(booking.slot))
    invalidate_exam(booking.examination_id)
    queue_task(send_booking_email, booking.id, "cancelled")
    return jsonify(message="Booking cancelled.", booking=booking_json(booking))


@admin_api.get("/examinations/<int:exam_id>/results")
def exam_results(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    bookings = evaluation_rules.eligible_bookings(exam)
    return jsonify(
        examination=exam_json(exam),
        counts=evaluation_rules.progress_counts(exam, bookings),
        stats=evaluation_rules.result_stats(exam, bookings),
        block_reason=evaluation_rules.publication_block_reason(exam, bookings),
        bookings=[booking_json(b, evaluation=True) for b in bookings],
    )


@admin_api.post("/examinations/<int:exam_id>/publish")
def publish(exam_id):
    exam = get_or_404(Examination, exam_id, "Examination")
    bookings = evaluation_rules.publish_results(exam)
    invalidate_exam(exam.id)
    queue_task(send_result_emails, exam.id)
    return jsonify(message=f"Results published for {len(bookings)} student(s).", examination=exam_json(exam))


@admin_api.get("/audit")
def audit_log():
    query = AuditLog.query
    action = request.args.get("action")
    if action:
        query = query.filter(AuditLog.action == action)
    q = query_text(request.args)
    if q:
        query = query.filter(or_(AuditLog.details.ilike(like(q), escape="\\"), AuditLog.path.ilike(like(q), escape="\\")))
    entries = query.order_by(AuditLog.id.desc()).limit(page_args(200)).all()
    return jsonify(
        entries=[
            {"id": e.id, "action": e.action, "path": e.path, "details": e.details,
             "actor": user_brief(e.actor), "created_at": iso_local(e.created_at)}
            for e in entries
        ],
        actions=[a for (a,) in db.session.query(AuditLog.action).distinct().order_by(AuditLog.action)],
    )


@admin_api.get("/evaluations/<int:evaluation_id>")
def get_evaluation(evaluation_id):
    return jsonify(evaluation=evaluation_json(get_or_404(Evaluation, evaluation_id, "Evaluation")))


@admin_api.get("/search")
def search():
    q = query_text(request.args)
    if not q or len(q) < 2:
        raise field_error("q", "Type at least 2 characters to search.")
    pattern = like(q)
    students = people_query(ROLE_STUDENT, {"q": q}).limit(10).all()
    examiners = people_query(ROLE_EXAMINER, {"q": q}).limit(10).all()
    exams = filtered_examinations({"q": q}).order_by(Examination.name).limit(10).all()
    student = db.aliased(User)
    bookings = (
        Booking.query.join(student, Booking.student_id == student.id)
        .join(Examination, Booking.examination_id == Examination.id)
        .filter(or_(student.name.ilike(pattern, escape="\\"), student.email.ilike(pattern, escape="\\"),
                    Examination.name.ilike(pattern, escape="\\")))
        .order_by(Booking.booked_at.desc())
        .limit(10)
        .all()
    )
    return jsonify(
        students=[user_json(s) for s in students],
        examiners=[user_json(e) for e in examiners],
        examinations=[exam_json(e, details=False) for e in exams],
        bookings=[booking_json(b) for b in bookings],
    )


def read_month(value):
    if not value:
        return previous_month(now_local().date())
    try:
        year, month = (int(part) for part in value.split("-"))
        return date(year, month, 1)
    except ValueError:
        raise field_error("month", "Use the format YYYY-MM.")


@admin_api.get("/reports/monthly")
def monthly_report_preview():
    month = read_month(request.args.get("month"))
    return jsonify(month=month.strftime("%Y-%m"), html=monthly_report_html(month))


@admin_api.post("/reports/monthly")
def monthly_report_send():
    month = read_month(Payload(request.get_json(silent=True)).text("month"))
    task_id = queue_task(send_monthly_report, month.isoformat())
    if task_id is None:
        raise ApiError("The background worker is not reachable. Is Redis running?", 503)
    return jsonify(message=f"The {month:%B %Y} report is being emailed to the Admin.", task_id=task_id), 202


@admin_api.post("/jobs/reminders")
def run_reminders():
    task_id = queue_task(send_daily_reminders)
    if task_id is None:
        raise ApiError("The background worker is not reachable. Is Redis running?", 503)
    return jsonify(message="Daily reminders are being sent.", task_id=task_id), 202

