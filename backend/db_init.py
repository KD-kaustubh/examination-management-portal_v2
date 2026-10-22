"""Table creation and initial Admin seeding (``flask init-db``).

Safe to rerun: only missing tables are created and an existing Admin is
never modified.
"""

import os
from datetime import datetime, timedelta

import click
from flask.cli import with_appcontext

# Importing models registers every table on db.metadata before create_all().
from backend.models import (
    ROLE_ADMIN,
    ROLE_EXAMINER,
    ROLE_STUDENT,
    SLOT_AVAILABLE,
    SLOT_COMPLETED,
    Booking,
    Course,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    RubricCriterion,
    User,
    db,
    utcnow,
)
from backend.services.evaluations import weighted_total
from backend.utils import utc_to_local

MIN_ADMIN_PASSWORD_LENGTH = 8


class InitializationError(RuntimeError):
    pass


def create_tables():
    db.create_all()


def init_db():
    """Create tables and seed the initial Admin. Returns (admin, created)."""
    create_tables()

    existing = User.query.filter_by(role=ROLE_ADMIN).order_by(User.id).first()
    if existing is not None:
        return existing, False

    email = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD") or ""
    name = (os.environ.get("ADMIN_NAME") or "").strip() or "Administrator"

    if not email or not password:
        raise InitializationError(
            "No Admin exists and ADMIN_EMAIL / ADMIN_PASSWORD are not set. "
            "Add them to your .env file (see .env.example) and run init-db again."
        )
    if len(password) < MIN_ADMIN_PASSWORD_LENGTH:
        raise InitializationError(
            f"ADMIN_PASSWORD must be at least {MIN_ADMIN_PASSWORD_LENGTH} characters long."
        )
    if User.query.filter_by(email=email).first() is not None:
        raise InitializationError(
            f"A non-admin user already uses {email}; refusing to promote it to Admin."
        )

    admin = User(name=name, email=email, password=password, role=ROLE_ADMIN)
    db.session.add(admin)
    db.session.commit()
    return admin, True


@click.command("init-db")
@with_appcontext
def init_db_command():
    """Create database tables and the initial Admin account if missing."""
    try:
        admin, created = init_db()
    except InitializationError as exc:
        raise click.ClickException(str(exc))
    if created:
        click.echo(f"Database ready. Created Admin account {admin.email}.")
    else:
        click.echo(f"Database ready. Admin already exists ({admin.email}); left unchanged.")


# Demo data (`flask seed-demo`) and manual job runs (`flask run-job`).

DEMO_PASSWORD_EXAMINER = "examiner123"
DEMO_PASSWORD_STUDENT = "student123"


def seed_demo():
    """Fill an empty portal with sample courses, people, slots and results."""
    if Course.query.first() is not None:
        raise InitializationError("The database already has courses; seed-demo only runs on an empty portal.")

    now = utcnow().replace(second=0, microsecond=0)
    local_today = utc_to_local(now).date()
    day = timedelta(days=1)

    examiners = [
        User(name=name, email=email, password=DEMO_PASSWORD_EXAMINER, role=ROLE_EXAMINER,
             department=dept, designation=desig, phone=phone)
        for name, email, dept, desig, phone in [
            ("Dr. Meera Iyer", "meera@emp.local", "Computer Science", "Associate Professor", "+91 98400 11111"),
            ("Prof. Arjun Rao", "arjun@emp.local", "Data Science", "Professor", "+91 98400 22222"),
            ("Dr. Kavya Nair", "kavya@emp.local", "Computer Science", "Assistant Professor", "+91 98400 33333"),
        ]
    ]
    students = [
        User(name=name, email=email, password=DEMO_PASSWORD_STUDENT, role=ROLE_STUDENT, department="BS Data Science")
        for name, email in [
            ("Aarav Sharma", "aarav@student.local"),
            ("Diya Patel", "diya@student.local"),
            ("Rohan Gupta", "rohan@student.local"),
            ("Ananya Singh", "ananya@student.local"),
            ("Vihaan Reddy", "vihaan@student.local"),
            ("Isha Kulkarni", "isha@student.local"),
        ]
    ]
    db.session.add_all(examiners + students)

    courses = {
        code: Course(code=code, name=name, description=desc)
        for code, name, desc in [
            ("MAD2", "Modern Application Development II", "Flask APIs, VueJS, Redis and Celery."),
            ("MAD1", "Modern Application Development I", "Flask, Jinja2 and SQLite web apps."),
            ("DBMS", "Database Management Systems", "Relational design, SQL and transactions."),
            ("PDSA", "Programming, Data Structures and Algorithms", "Python data structures and algorithms."),
        ]
    }
    db.session.add_all(courses.values())

    def exam(course, name, exam_type, status, slot_days, booking_days, duration=30, marks=100, instructions=None):
        e = Examination(
            course=courses[course], name=name, exam_type=exam_type, status=status,
            duration_minutes=duration, maximum_marks=marks, instructions=instructions,
            slot_creation_start=now + slot_days[0] * day, slot_creation_end=now + slot_days[1] * day,
            booking_start=now + booking_days[0] * day, booking_end=now + booking_days[1] * day,
        )
        db.session.add(e)
        return e

    def rubric(e, items):
        for name, maximum, weight, desc in items:
            e.rubric_criteria.append(
                RubricCriterion(criterion_name=name, maximum_marks=maximum, weightage=weight, description=desc)
            )

    def assign(e, *people):
        for person in people:
            db.session.add(ExaminerAssignment(examination=e, examiner=person))

    def slot(e, examiner, offset_days, hour, capacity=3, status=SLOT_AVAILABLE):
        start = datetime(2000, 1, 1, hour)
        s = ExaminationSlot(
            examination=e, examiner=examiner, exam_date=local_today + offset_days * day,
            start_time=start.time(), end_time=(start + timedelta(minutes=max(e.duration_minutes, 30))).time(),
            capacity=capacity, status=status, meeting_link="https://meet.google.com/emp-demo",
        )
        db.session.add(s)
        return s

    viva_rubric = [
        ("Concept clarity", 10, 40, "Explains the core ideas correctly."),
        ("Code walkthrough", 10, 40, "Can navigate and justify their code."),
        ("Communication", 10, 20, "Clear, structured answers."),
    ]

    # 1. Booking open now: students can book these slots.
    mad2 = exam("MAD2", "MAD2 Final Viva", "viva", "booking_open", (-10, -2), (-1, 6), duration=20,
                instructions="Keep your project repository and demo video ready. Join 5 minutes early.")
    rubric(mad2, viva_rubric)
    assign(mad2, examiners[0], examiners[1])
    mad2_slots = [slot(mad2, examiners[0], 7, 10), slot(mad2, examiners[0], 7, 11),
                  slot(mad2, examiners[1], 8, 15, capacity=2)]

    # 2. Slot creation open: examiners can add slots.
    mad1 = exam("MAD1", "MAD1 Project Demo", "project_demo", "slot_creation", (-1, 4), (5, 10),
                instructions="Demo your MAD1 project end to end.")
    rubric(mad1, [("Functionality", 20, 50, None), ("Code quality", 10, 30, None), ("Presentation", 10, 20, None)])
    assign(mad1, examiners[0], examiners[2])

    # 3. Closed, slot in the past: evaluations pending.
    pdsa = exam("PDSA", "PDSA Practical", "practical", "closed", (-20, -15), (-14, -3), duration=45, marks=50)
    rubric(pdsa, [("Correctness", 10, 60, None), ("Efficiency", 10, 40, None)])
    assign(pdsa, examiners[2])
    pdsa_slot = slot(pdsa, examiners[2], -2, 14, capacity=4)

    # 4. Completed with published results.
    dbms = exam("DBMS", "DBMS Viva", "viva", "completed", (-40, -32), (-31, -20), duration=20)
    rubric(dbms, viva_rubric)
    assign(dbms, examiners[1])
    dbms_slot = slot(dbms, examiners[1], -12, 10, capacity=4, status=SLOT_COMPLETED)

    # 5. Still a draft.
    exam("MAD2", "MAD2 Quiz Assessment", "assessment", "draft", (5, 10), (11, 15))
    db.session.flush()

    for s, people in [(mad2_slots[0], students[:2]), (mad2_slots[2], students[2:4])]:
        for student in people:
            db.session.add(Booking(student=student, slot=s, booked_at=now - day))
    for student in students[:3]:
        db.session.add(Booking(student=student, slot=pdsa_slot, booked_at=now - 10 * day))

    remarks = ["Excellent understanding.", "Good, revise normalisation.", "Solid answers.",
               "Needs more practice with SQL joins."]
    criteria = sorted(dbms.rubric_criteria, key=lambda c: c.criterion_name)
    for i, student in enumerate(students[:4]):
        booking = Booking(student=student, slot=dbms_slot, status="completed", booked_at=now - 25 * day)
        db.session.add(booking)
        db.session.flush()
        marks = {c.id: max(c.maximum_marks - (i + j) % 4, 4) for j, c in enumerate(criteria)}
        evaluation = Evaluation(
            booking=booking, examiner_id=examiners[1].id, status="published", remarks=remarks[i],
            total_marks=weighted_total(dbms, criteria, marks),
            evaluated_at=now - 12 * day, published_at=now - 10 * day,
        )
        for c in criteria:
            evaluation.scores.append(EvaluationScore(rubric_criterion=c, marks_awarded=marks[c.id]))
        db.session.add(evaluation)
    dbms.results_published = True

    db.session.flush()
    for s in mad2_slots:
        s.refresh_status()
    db.session.commit()
    return {"examiners": len(examiners), "students": len(students), "courses": len(courses)}


@click.command("seed-demo")
@with_appcontext
def seed_demo_command():
    """Add sample courses, examinations, examiners, students and results."""
    try:
        init_db()
        counts = seed_demo()
    except InitializationError as exc:
        raise click.ClickException(str(exc))
    click.echo(
        f"Demo data added: {counts['courses']} courses, {counts['examiners']} examiners "
        f"(password {DEMO_PASSWORD_EXAMINER}), {counts['students']} students (password {DEMO_PASSWORD_STUDENT})."
    )


@click.command("run-job")
@click.argument("job", type=click.Choice(["reminders", "report"]))
@click.option("--month", help="Report month as YYYY-MM (default: last month).")
@with_appcontext
def run_job_command(job, month):
    """Run a scheduled job now, in this process (handy for demos)."""
    from backend.tasks import send_daily_reminders, send_monthly_report

    if job == "reminders":
        result = send_daily_reminders.apply().get()
    else:
        result = send_monthly_report.apply(args=(f"{month}-01" if month else None,)).get()
    click.echo(f"{job} finished: {result}")
