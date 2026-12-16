"""Background jobs (Celery).

Scheduled:  daily examination reminders, monthly report to the Admin.
Triggered:  CSV export of a student's history, result publication emails,
            booking confirmation / cancellation / reschedule emails.
"""

import csv
import io
import logging
import os
import secrets
import time
import uuid
from datetime import date, datetime, timedelta

import redis
from celery import shared_task
from flask import current_app, render_template
from kombu.exceptions import OperationalError as BrokerError
from redis.exceptions import RedisError
from sqlalchemy import func

from backend.mailer import send_email
from backend.models import (
    BOOKING_BOOKED,
    BOOKING_COMPLETED,
    ROLE_ADMIN,
    Booking,
    Course,
    Evaluation,
    Examination,
    ExaminationSlot,
    ExportJob,
    User,
    db,
    utcnow,
)
from backend.services.windows import slot_has_started
from backend.utils import display_local, local_midnight_utc, local_to_utc, now_local

log = logging.getLogger(__name__)


BROKER_RETRY_AFTER_SECONDS = 30
_broker_down_until = 0.0


def queue_task(task, *args):
    """Queue a task; return its id, or None when the broker is unreachable.

    Notifications are best-effort: a missing broker must never slow down or
    break a booking, so publishing is not retried and, after a failure, the
    broker is skipped for a short while.
    """
    global _broker_down_until
    if time.monotonic() < _broker_down_until:
        log.warning("Broker marked unavailable; %s not queued.", task.name)
        return None
    try:
        broker_url = task.app.conf.broker_url or ""
        # Kombu retries a refused connection for a long time, so check first.
        if broker_url.startswith("redis://") and not task.app.conf.task_always_eager:
            redis.Redis.from_url(broker_url, socket_connect_timeout=1, socket_timeout=1).ping()
        return task.apply_async(args=args, retry=False).id
    except (BrokerError, RedisError, ConnectionError, OSError) as exc:
        _broker_down_until = time.monotonic() + BROKER_RETRY_AFTER_SECONDS
        log.warning("Could not queue %s: %s", task.name, exc)
        return None


def app_url(path=""):
    return current_app.config.get("APP_BASE_URL", "http://127.0.0.1:5000").rstrip("/") + "/#" + path


def proctor_label(examiner):
    """Students see examiners only by their proctor ID."""
    return f"Proctor {examiner.proctor_id}"


def slot_when(slot):
    return f"{slot.exam_date:%a, %d %b %Y}, {slot.start_time:%H:%M}–{slot.end_time:%H:%M} " \
           f"{current_app.config['TIMEZONE_NAME']}"


def notice(to, subject, heading, paragraphs, rows=None, link=None, attachments=()):
    html = render_template(
        "email/notice.html", heading=heading, paragraphs=paragraphs, rows=rows or [],
        link=link, app_url=app_url(),
    )
    return send_email(to, subject, html, attachments=attachments)


MAX_FAILED_EMAILS_IN_A_ROW = 3


def send_each(items, send):
    """Call send(item) for every item; returns the items whose email went out.

    A failed email is logged and skipped, so it does not cost the others theirs. Several
    failures in a row mean the mail server is down, and each can wait for a timeout, so stop.
    """
    items, sent, failed = list(items), [], 0
    for item in items:
        try:
            send(item)
        except OSError as exc:  # includes every smtplib error
            log.warning("An email in a batch failed: %s", exc)
            failed += 1
            if failed == MAX_FAILED_EMAILS_IN_A_ROW:
                log.error("Mail server unavailable; sent %d of %d emails.", len(sent), len(items))
                break
        else:
            sent.append(item)
            failed = 0
    return sent


# a. Daily reminder


@shared_task(name="emp.send_daily_reminders")
def send_daily_reminders():
    """Remind students of examinations today and tomorrow (once per day each)."""
    today = now_local().date()
    tomorrow = today + timedelta(days=1)
    bookings = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(
            Booking.status == BOOKING_BOOKED,
            ExaminationSlot.exam_date.in_((today, tomorrow)),
            ExaminationSlot.status.in_(("available", "full")),
        )
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)
        .all()
    )
    per_student = {}
    for booking in bookings:
        if booking.reminder_sent_on == today or slot_has_started(booking.slot):
            continue
        per_student.setdefault(booking.student_id, []).append(booking)

    def send(bookings_for_student):
        student = bookings_for_student[0].student
        items = [
            {
                "exam": b.examination.name,
                "course": f"{b.examination.course.code} – {b.examination.course.name}",
                "type": b.examination.exam_type.replace("_", " ").title(),
                "when": slot_when(b.slot),
                "day": "Today" if b.slot.exam_date == today else "Tomorrow",
                "examiner": proctor_label(b.slot.examiner),
                "duration": b.examination.duration_minutes,
                "instructions": b.examination.instructions
                or "Join on time with your student ID. Keep your project/notes ready if required.",
                "meeting_link": b.slot.meeting_link,
            }
            for b in bookings_for_student
        ]
        html = render_template("email/reminder.html", student=student, items=items, app_url=app_url("/student"))
        send_email(student.email, f"Reminder: {len(items)} upcoming examination(s)", html)
        for b in bookings_for_student:
            b.reminder_sent_on = today
        db.session.commit()

    sent = send_each(per_student.values(), send)
    log.info("Daily reminders sent to %d student(s).", len(sent))
    return {"students": len(sent), "bookings": sum(len(v) for v in sent)}


# b. Monthly report


def previous_month(today):
    first = today.replace(day=1)
    return (first - timedelta(days=1)).replace(day=1)


def next_month(month):
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1)


def monthly_stats(month):
    start, end = month, next_month(month)
    # exam_date is a local date; the *_at columns are UTC, so compare them with local midnights.
    start_dt, end_dt = local_midnight_utc(start), local_midnight_utc(end)
    in_month = (ExaminationSlot.exam_date >= start) & (ExaminationSlot.exam_date < end)

    completed = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(in_month, Booking.status == BOOKING_COMPLETED)
    )
    month_evaluations = Evaluation.query.filter(
        Evaluation.status != "draft", Evaluation.evaluated_at >= start_dt, Evaluation.evaluated_at < end_dt
    )
    pending = [
        b
        for b in Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(Booking.status == BOOKING_BOOKED)
        .all()
        if slot_has_started(b.slot)
    ]
    top = (
        db.session.query(User.name, User.department, func.count(Evaluation.id))
        .join(Evaluation, Evaluation.examiner_id == User.id)
        .filter(Evaluation.status != "draft", Evaluation.evaluated_at >= start_dt, Evaluation.evaluated_at < end_dt)
        .group_by(User.id)
        .order_by(func.count(Evaluation.id).desc(), User.name)
        .limit(5)
        .all()
    )
    per_exam = (
        db.session.query(
            Examination.name,
            Course.code,
            func.count(Booking.id),
            func.avg(Evaluation.total_marks),
            Examination.maximum_marks,
        )
        .join(Course, Examination.course_id == Course.id)
        .join(Booking, Booking.examination_id == Examination.id)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .outerjoin(Evaluation, (Evaluation.booking_id == Booking.id) & (Evaluation.status != "draft"))
        .filter(in_month, Booking.status == BOOKING_COMPLETED)
        .group_by(Examination.id, Course.id)  # Postgres needs every selected table grouped
        .order_by(Course.code, Examination.name)
        .all()
    )
    return {
        "month": month,
        "month_label": month.strftime("%B %Y"),
        "exams_conducted": completed.with_entities(func.count(func.distinct(Booking.examination_id))).scalar(),
        "students_evaluated": month_evaluations.join(Booking, Evaluation.booking_id == Booking.id)
        .with_entities(func.count(func.distinct(Booking.student_id)))
        .scalar(),
        "evaluations": month_evaluations.count(),
        "completed_bookings": completed.count(),
        "new_bookings": Booking.query.filter(Booking.booked_at >= start_dt, Booking.booked_at < end_dt).count(),
        "cancellations": Booking.query.filter(Booking.cancelled_at >= start_dt, Booking.cancelled_at < end_dt).count(),
        "pending_evaluations": len(pending),
        "top_examiners": [{"name": n, "department": d, "evaluations": c} for n, d, c in top],
        "per_exam": [
            {
                "name": name,
                "course": code,
                "completed": count,
                "average": round(avg, 2) if avg is not None else None,
                "maximum": maximum,
            }
            for name, code, count, avg, maximum in per_exam
        ],
    }


def monthly_report_html(month):
    stats = monthly_stats(month)
    return render_template(
        "email/monthly_report.html", stats=stats, generated=display_local(utcnow()),
        timezone=current_app.config["TIMEZONE_NAME"], app_url=app_url("/admin"),
    )


@shared_task(name="emp.send_monthly_report")
def send_monthly_report(month_iso=None):
    month = date.fromisoformat(month_iso) if month_iso else previous_month(now_local().date())
    html = monthly_report_html(month)
    reports = os.path.join(current_app.instance_path, "reports")
    os.makedirs(reports, exist_ok=True)
    file_name = f"monthly_report_{month:%Y_%m}.html"
    with open(os.path.join(reports, file_name), "w", encoding="utf-8") as fh:
        fh.write(html)
    admins = [u.email for u in User.query.filter_by(role=ROLE_ADMIN, is_active=True)]
    if admins:
        send_email(admins, f"EMP monthly examination report – {month:%B %Y}", html,
                   attachments=[(file_name, html.encode("utf-8"), "text/html")])
    return {"month": month.isoformat(), "recipients": len(admins), "file": file_name}


# c. CSV export of a student's examination history

CSV_HEADER = [
    "Student ID", "Student Name", "Examination Name", "Examination Type", "Course",
    "Examination Date", "Start Time", "Examiner", "Marks Obtained", "Maximum Marks", "Booking Status",
]


def history_rows(student):
    bookings = (
        Booking.query.filter_by(student_id=student.id)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .order_by(ExaminationSlot.exam_date.desc(), ExaminationSlot.start_time.desc())
        .all()
    )
    for b in bookings:
        exam, slot, evaluation = b.examination, b.slot, b.evaluation
        # Marks are shown only once the Admin has published them.
        published = evaluation is not None and evaluation.status == "published" and exam.results_published
        yield [
            student.id, student.name, exam.name, exam.exam_type.replace("_", " ").title(),
            f"{exam.course.code} - {exam.course.name}", slot.exam_date.isoformat(), slot.start_time.strftime("%H:%M"),
            proctor_label(slot.examiner), evaluation.total_marks if published else "", exam.maximum_marks, b.status.capitalize(),
        ]


@shared_task(name="emp.export_history_csv", bind=True)
def export_history_csv(self, job_id):
    job = db.session.get(ExportJob, job_id)
    if job is None:
        return None
    job.status = "running"
    job.task_id = self.request.id
    db.session.commit()
    try:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_HEADER)
        rows = list(history_rows(job.user))
        writer.writerows(rows)
        content = buffer.getvalue().encode("utf-8")

        folder = os.path.join(current_app.instance_path, "exports")
        os.makedirs(folder, exist_ok=True)
        job.file_name = f"history_{job.user_id}_{job.id}_{uuid.uuid4().hex[:8]}.csv"
        with open(os.path.join(folder, job.file_name), "wb") as fh:
            fh.write(content)
        job.row_count = len(rows)
        job.status = "done"
        job.finished_at = utcnow()
        db.session.commit()
    except Exception as exc:  # recorded on the job so the page can show it
        db.session.rollback()
        job = db.session.get(ExportJob, job_id)
        job.status = "failed"
        job.error = str(exc)[:500]
        job.finished_at = utcnow()
        db.session.commit()
        raise

    # The alert: an email with the CSV attached (the page also polls the job).
    try:
        notice(
            job.user.email, "Your examination history export is ready", "Export complete",
            [f"Hi {job.user.name}, your examination history ({job.row_count} record(s)) is attached as a CSV file.",
             "You can also download it from your dashboard."],
            link=app_url("/student"),
            attachments=[("examination_history.csv", content, "text/csv")],
        )
    except OSError as exc:
        log.warning("Export %s finished but the alert email failed: %s", job.id, exc)
    return {"job": job.id, "rows": job.row_count}


# Notifications


@shared_task(name="emp.send_result_emails")
def send_result_emails(exam_id):
    exam = db.session.get(Examination, exam_id)
    if exam is None or not exam.results_published:
        return 0
    evaluations = (
        Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
        .filter(Booking.examination_id == exam.id, Evaluation.status == "published")
        .all()
    )

    def send(evaluation):
        student = evaluation.booking.student
        notice(
            student.email, f"Results published: {exam.name}", "Your result is available",
            [f"Hi {student.name}, the results for {exam.name} ({exam.course.code}) have been published."],
            rows=[("Marks", f"{evaluation.total_marks:g} / {exam.maximum_marks:g}"),
                  ("Examiner", proctor_label(evaluation.examiner or evaluation.booking.slot.examiner)),
                  ("Remarks", evaluation.remarks or "—")],
            link=app_url(f"/student/results/{evaluation.id}"),
        )

    return len(send_each(evaluations, send))


def _ics_text(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line):
    # RFC 5545: lines longer than 75 characters continue on the next line after a space.
    parts = [line[i:i + 74] for i in range(0, len(line), 74)] or [""]
    return "\r\n ".join(parts)


def calendar_invite(booking, cancelled=False):
    """An .ics file for the booking's slot; the same UID updates or cancels it in the calendar."""
    slot, exam = booking.slot, booking.examination
    utc = "%Y%m%dT%H%M%SZ"
    start = local_to_utc(datetime.combine(slot.exam_date, slot.start_time))
    end = local_to_utc(datetime.combine(slot.exam_date, slot.end_time))
    now = utcnow()
    details = f"Examiner: {proctor_label(slot.examiner)}. {exam.instructions or ''}".strip()
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//EMP//Examination Management Portal//EN",
        f"METHOD:{'CANCEL' if cancelled else 'PUBLISH'}",
        "BEGIN:VEVENT",
        f"UID:booking-{booking.id}@emp",
        f"SEQUENCE:{int(now.timestamp())}",  # always increases, so calendars take the newest version
        f"DTSTAMP:{now:{utc}}", f"DTSTART:{start:{utc}}", f"DTEND:{end:{utc}}",
        f"SUMMARY:{_ics_text(f'{exam.name} ({exam.course.code})')}",
        f"DESCRIPTION:{_ics_text(details)}",
        f"LOCATION:{_ics_text(slot.meeting_link or 'Online')}",
        f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return ("\r\n".join(_ics_fold(line) for line in lines) + "\r\n").encode("utf-8")


def invite_attachment(booking, cancelled=False):
    return ("examination.ics", calendar_invite(booking, cancelled), "text/calendar")


@shared_task(name="emp.send_welcome_emails")
def send_welcome_emails(user_ids):
    """Give each imported student a temporary password and email it.

    The password is made here, so it never travels through the broker.
    """
    def send(user):
        password = secrets.token_urlsafe(9)
        user.set_password(password)
        db.session.commit()
        notice(
            user.email, "Your EMP student account", "Welcome to the Examination Management Portal",
            [f"Hi {user.name}, the Admin has created a student account for you.",
             "Log in with the details below, then change your password under My profile."],
            rows=[("Email", user.email), ("Temporary password", password)],
            link=app_url("/login"),
        )

    return len(send_each(User.query.filter(User.id.in_(user_ids)).order_by(User.id), send))


BOOKING_SUBJECTS = {
    "booked": ("Booking confirmed", "Your examination slot is booked."),
    "cancelled": ("Booking cancelled", "Your booking has been cancelled and the seat released."),
    "rescheduled": ("Booking rescheduled", "The Admin has moved your booking to a new slot."),
    "waitlist": ("Booked from the waitlist", "A seat opened up, so you have been booked into the slot you were waiting for."),
}


def queue_waitlist_emails(bookings):
    for booking in bookings:
        queue_task(send_booking_email, booking.id, "waitlist")


@shared_task(name="emp.send_booking_email")
def send_booking_email(booking_id, kind):
    booking = db.session.get(Booking, booking_id)
    if booking is None or kind not in BOOKING_SUBJECTS:
        return False
    subject, intro = BOOKING_SUBJECTS[kind]
    exam, slot = booking.examination, booking.slot
    notice(
        booking.student.email, f"{subject}: {exam.name}", subject, [f"Hi {booking.student.name}. {intro}"],
        rows=[("Examination", f"{exam.name} ({exam.course.code})"), ("When", slot_when(slot)),
              ("Examiner", proctor_label(slot.examiner)), ("Meeting link", slot.meeting_link or "Will be shared by the examiner")],
        link=app_url("/student/bookings"),
        attachments=[invite_attachment(booking, cancelled=kind == "cancelled")],
    )
    return True


@shared_task(name="emp.send_slot_change_emails")
def send_slot_change_emails(slot_id):
    slot = db.session.get(ExaminationSlot, slot_id)
    if slot is None:
        return 0

    def send(booking):
        notice(
            booking.student.email, f"Slot updated: {slot.examination.name}", "Your examination slot has changed",
            [f"Hi {booking.student.name}. The Admin has updated your examination slot. Please note the details below."],
            rows=[("Examination", slot.examination.name), ("When", slot_when(slot)),
                  ("Examiner", proctor_label(slot.examiner)), ("Meeting link", slot.meeting_link or "—")],
            link=app_url("/student/bookings"),
            attachments=[invite_attachment(booking)],
        )

    return len(send_each([b for b in slot.bookings if b.status == BOOKING_BOOKED], send))
