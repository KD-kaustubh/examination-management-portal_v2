"""Database models for the Examination Management Portal.

Datetimes are stored as naive UTC (``utcnow()``); convert only for display.

Enumerated fields are strings guarded by CHECK constraints. Rules that need
other rows (roles, marks vs. maximums) live in ``validate_integrity()``,
which runs before every ORM flush. Bulk ``update()``/``insert()`` and raw
SQL skip it; only the database constraints apply there.
"""

import random
from datetime import datetime, timezone

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, validates
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    # SQLite ignores foreign keys unless this is switched on for each connection.
    if dbapi_connection.__class__.__module__.startswith("sqlite3"):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _related(obj, session, relationship, fk_column, model):
    """Return the related object from whichever side changed.

    If only the foreign-key id changed, a loaded relationship is stale.
    """
    if inspect(obj).attrs[relationship].history.has_changes():
        return getattr(obj, relationship)
    fk_value = getattr(obj, fk_column)
    if fk_value is not None:
        return session.get(model, fk_value)
    return getattr(obj, relationship)


def _in(column, values):
    allowed = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({allowed})"


ROLE_ADMIN = "admin"
ROLE_EXAMINER = "examiner"
ROLE_STUDENT = "student"
ROLES = (ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT)

COURSE_STATUSES = ("active", "archived")
EXAM_STATUSES = ("draft", "slot_creation", "booking_open", "closed", "completed")
EXAM_TYPES = ("viva", "practical", "project_demo", "assessment")

SLOT_AVAILABLE = "available"
SLOT_FULL = "full"
SLOT_CANCELLED = "cancelled"
SLOT_COMPLETED = "completed"
SLOT_STATUSES = (SLOT_AVAILABLE, SLOT_FULL, SLOT_CANCELLED, SLOT_COMPLETED)

BOOKING_BOOKED = "booked"
BOOKING_COMPLETED = "completed"
BOOKING_CANCELLED = "cancelled"
BOOKING_STATUSES = (BOOKING_BOOKED, BOOKING_COMPLETED, BOOKING_CANCELLED)
# Any booking that is not cancelled counts as "active": it holds a seat and
# blocks the student from booking another slot of the same examination.
ACTIVE_BOOKING_SQL = f"status != '{BOOKING_CANCELLED}'"

EVALUATION_STATUSES = ("draft", "submitted", "published")


def new_proctor_id(session):
    with session.no_autoflush:
        taken = {row[0] for row in session.query(User.proctor_id).filter(User.proctor_id.isnot(None))}
    taken |= {obj.proctor_id for obj in session.new if isinstance(obj, User) and obj.proctor_id}
    free = [f"P{n}" for n in range(100, 1000) if f"P{n}" not in taken]
    if not free:
        raise ValueError("All proctor IDs are in use.")
    return random.choice(free)


class User(db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="ck_users_role"),
        # Only examiners carry a proctor ID.
        CheckConstraint(f"proctor_id IS NULL OR role = '{ROLE_EXAMINER}'", name="ck_users_proctor_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    # Deactivated accounts are refused at login and on every API request.
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    department = db.Column(db.String(120))
    phone = db.Column(db.String(10), unique=True)
    designation = db.Column(db.String(120))
    # "P" + 3 digits, shown to students instead of the examiner's name. Kept for
    # life (even if deactivated) and, since users are never deleted, never reused.
    proctor_id = db.Column(db.String(4), unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    examiner_assignments = db.relationship("ExaminerAssignment", back_populates="examiner")
    slots = db.relationship("ExaminationSlot", back_populates="examiner")
    bookings = db.relationship("Booking", back_populates="student")

    def __init__(self, **kwargs):
        password = kwargs.pop("password", None)
        super().__init__(**kwargs)
        if password is not None:
            self.set_password(password)

    @validates("email")
    def _normalize_email(self, key, value):
        value = (value or "").strip().lower()
        if not value or "@" not in value:
            raise ValueError("A valid email address is required.")
        return value

    @validates("role")
    def _validate_role(self, key, value):
        if value not in ROLES:
            raise ValueError(f"Invalid role: {value!r}")
        return value

    def validate_integrity(self, session):
        if self.role == ROLE_EXAMINER and self.proctor_id is None:
            self.proctor_id = new_proctor_id(session)
        if self.role == ROLE_ADMIN:
            with session.no_autoflush:
                other = session.query(User.id).filter(User.role == ROLE_ADMIN, User.id != self.id).first()
            pending = [u for u in session.new if isinstance(u, User) and u is not self and u.role == ROLE_ADMIN]
            if other is not None or pending:
                raise ValueError("Only one Admin account can exist.")

    def set_password(self, password):
        if not password:
            raise ValueError("Password must not be empty.")
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"


class Course(db.Model):
    __tablename__ = "courses"
    __table_args__ = (CheckConstraint(_in("status", COURSE_STATUSES), name="ck_courses_status"),)

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), nullable=False, unique=True)
    name = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="active")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    examinations = db.relationship("Examination", back_populates="course")

    @validates("code")
    def _normalize_code(self, key, value):
        value = (value or "").strip().upper()
        if not value:
            raise ValueError("Course code is required.")
        return value

    def __repr__(self):
        return f"<Course {self.code}>"


class Examination(db.Model):
    __tablename__ = "examinations"
    __table_args__ = (
        CheckConstraint(_in("status", EXAM_STATUSES), name="ck_examinations_status"),
        CheckConstraint("duration_minutes > 0", name="ck_examinations_duration"),
        CheckConstraint("maximum_marks > 0", name="ck_examinations_maximum_marks"),
        CheckConstraint(
            "slot_creation_start IS NULL OR slot_creation_end IS NULL"
            " OR slot_creation_end > slot_creation_start",
            name="ck_examinations_slot_window",
        ),
        CheckConstraint(
            "booking_start IS NULL OR booking_end IS NULL OR booking_end > booking_start",
            name="ck_examinations_booking_window",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id"), nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    exam_type = db.Column(db.String(50), nullable=False)
    duration_minutes = db.Column(db.Integer, nullable=False)
    maximum_marks = db.Column(db.Float, nullable=False)
    # Windows are optional while an examination is still a draft.
    slot_creation_start = db.Column(db.DateTime)
    slot_creation_end = db.Column(db.DateTime)
    booking_start = db.Column(db.DateTime)
    booking_end = db.Column(db.DateTime)
    status = db.Column(db.String(20), nullable=False, default="draft")
    results_published = db.Column(db.Boolean, nullable=False, default=False)
    # Shown to students and included in the daily reminder.
    instructions = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    course = db.relationship("Course", back_populates="examinations")
    rubric_criteria = db.relationship(
        "RubricCriterion", back_populates="examination", cascade="all, delete-orphan"
    )
    examiner_assignments = db.relationship(
        "ExaminerAssignment", back_populates="examination", cascade="all, delete-orphan"
    )
    slots = db.relationship("ExaminationSlot", back_populates="examination")

    @validates("duration_minutes")
    def _validate_duration(self, key, value):
        if value is None or value <= 0:
            raise ValueError("Duration must be a positive number of minutes.")
        return value

    @validates("maximum_marks")
    def _validate_maximum_marks(self, key, value):
        if value is None or value <= 0:
            raise ValueError("Maximum marks must be positive.")
        return value

    def __repr__(self):
        return f"<Examination {self.name}>"


class RubricCriterion(db.Model):
    __tablename__ = "rubric_criteria"
    __table_args__ = (
        UniqueConstraint("examination_id", "criterion_name", name="uq_rubric_exam_name"),
        CheckConstraint("maximum_marks > 0", name="ck_rubric_maximum_marks"),
        CheckConstraint("weightage > 0 AND weightage <= 100", name="ck_rubric_weightage"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examinations.id"), nullable=False, index=True
    )
    criterion_name = db.Column(db.String(200), nullable=False)
    maximum_marks = db.Column(db.Float, nullable=False)
    # Percentage of the examination total this criterion represents.
    weightage = db.Column(db.Float, nullable=False)
    description = db.Column(db.Text)

    examination = db.relationship("Examination", back_populates="rubric_criteria")
    scores = db.relationship("EvaluationScore", back_populates="rubric_criterion")

    @validates("maximum_marks")
    def _validate_maximum_marks(self, key, value):
        if value is None or value <= 0:
            raise ValueError("Criterion maximum marks must be positive.")
        return value

    @validates("weightage")
    def _validate_weightage(self, key, value):
        if value is None or not 0 < value <= 100:
            raise ValueError("Weightage must be greater than 0 and at most 100.")
        return value


class ExaminerAssignment(db.Model):
    __tablename__ = "examiner_assignments"
    __table_args__ = (
        UniqueConstraint("examination_id", "examiner_id", name="uq_assignment_exam_examiner"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examinations.id"), nullable=False, index=True
    )
    examiner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    examination = db.relationship("Examination", back_populates="examiner_assignments")
    examiner = db.relationship("User", back_populates="examiner_assignments")

    def validate_integrity(self, session):
        examiner = _related(self, session, "examiner", "examiner_id", User)
        if examiner is None or examiner.role != ROLE_EXAMINER:
            raise ValueError("Only users with the examiner role can be assigned to an examination.")


class ExaminationSlot(db.Model):
    __tablename__ = "examination_slots"
    __table_args__ = (
        CheckConstraint(_in("status", SLOT_STATUSES), name="ck_slots_status"),
        CheckConstraint("capacity > 0", name="ck_slots_capacity"),
        CheckConstraint("end_time > start_time", name="ck_slots_time_order"),
        # Target for the composite foreign key on bookings.
        UniqueConstraint("id", "examination_id", name="uq_slots_id_exam"),
    )

    id = db.Column(db.Integer, primary_key=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examinations.id"), nullable=False, index=True
    )
    examiner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    exam_date = db.Column(db.Date, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    capacity = db.Column(db.Integer, nullable=False)
    status = db.Column(db.String(20), nullable=False, default=SLOT_AVAILABLE)
    meeting_link = db.Column(db.String(500))
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    examination = db.relationship("Examination", back_populates="slots")
    examiner = db.relationship("User", back_populates="slots")
    bookings = db.relationship(
        "Booking", back_populates="slot", foreign_keys="[Booking.slot_id, Booking.examination_id]"
    )
    waitlist_entries = db.relationship("WaitlistEntry", back_populates="slot")

    @validates("capacity")
    def _validate_capacity(self, key, value):
        if value is None or value <= 0:
            raise ValueError("Slot capacity must be a positive integer.")
        return value

    def active_booking_count(self):
        return Booking.query.filter(
            Booking.slot_id == self.id, Booking.status != BOOKING_CANCELLED
        ).count()

    def available_seats(self):
        # Always derived from bookings; there is no stored seat counter.
        return max(self.capacity - self.active_booking_count(), 0)

    def refresh_status(self):
        """Switch between available and full after a booking change.

        Cancelled and completed slots keep their status.
        """
        if self.status in (SLOT_AVAILABLE, SLOT_FULL):
            self.status = SLOT_FULL if self.available_seats() == 0 else SLOT_AVAILABLE

    def validate_integrity(self, session):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValueError("Slot end time must be after its start time.")
        examiner = _related(self, session, "examiner", "examiner_id", User)
        if examiner is None or examiner.role != ROLE_EXAMINER:
            raise ValueError("A slot must be owned by a user with the examiner role.")


class Booking(db.Model):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint(_in("status", BOOKING_STATUSES), name="ck_bookings_status"),
        CheckConstraint(
            f"(status = '{BOOKING_CANCELLED}' AND cancelled_at IS NOT NULL)"
            f" OR (status != '{BOOKING_CANCELLED}' AND cancelled_at IS NULL)",
            name="ck_bookings_cancelled_at",
        ),
        # examination_id is copied from the slot so the rule below can be an
        # index; this composite key keeps it equal to the slot's examination.
        ForeignKeyConstraint(
            ["slot_id", "examination_id"],
            ["examination_slots.id", "examination_slots.examination_id"],
            name="fk_bookings_slot_exam",
        ),
        # One non-cancelled booking per student per examination; cancelled
        # rows are kept as history.
        Index(
            "uq_bookings_one_active_per_exam",
            "student_id",
            "examination_id",
            unique=True,
            sqlite_where=text(ACTIVE_BOOKING_SQL),
            postgresql_where=text(ACTIVE_BOOKING_SQL),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    slot_id = db.Column(db.Integer, nullable=False, index=True)
    examination_id = db.Column(
        db.Integer, db.ForeignKey("examinations.id"), nullable=False, index=True
    )
    status = db.Column(db.String(20), nullable=False, default=BOOKING_BOOKED)
    booked_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    cancelled_at = db.Column(db.DateTime)
    # Set when the Admin moves the booking to another slot.
    rescheduled_from_slot_id = db.Column(db.Integer, db.ForeignKey("examination_slots.id"))
    rescheduled_at = db.Column(db.DateTime)
    # Local date of the last reminder email, so the daily job sends one per day.
    reminder_sent_on = db.Column(db.Date)

    student = db.relationship("User", back_populates="bookings")
    # Setting `slot` fills in both slot_id and examination_id.
    slot = db.relationship(
        "ExaminationSlot", back_populates="bookings", foreign_keys=[slot_id, examination_id]
    )
    examination = db.relationship("Examination", foreign_keys=[examination_id], viewonly=True)
    evaluation = db.relationship("Evaluation", back_populates="booking", uselist=False)

    @property
    def is_active(self):
        return self.status != BOOKING_CANCELLED

    def cancel(self):
        """Mark as cancelled. Rows are never deleted, so history is preserved."""
        if self.status == BOOKING_CANCELLED:
            return
        self.status = BOOKING_CANCELLED
        self.cancelled_at = utcnow()

    def validate_integrity(self, session):
        student = _related(self, session, "student", "student_id", User)
        if student is None or student.role != ROLE_STUDENT:
            raise ValueError("Only students can hold bookings.")
        if self.examination_id is None:
            slot = self.resolved_slot(session)
            if slot is not None:
                self.examination_id = slot.examination_id

    def resolved_slot(self, session):
        return _related(self, session, "slot", "slot_id", ExaminationSlot)


class Evaluation(db.Model):
    __tablename__ = "evaluations"
    __table_args__ = (
        CheckConstraint(_in("status", EVALUATION_STATUSES), name="ck_evaluations_status"),
        CheckConstraint("total_marks IS NULL OR total_marks >= 0", name="ck_evaluations_total"),
    )

    id = db.Column(db.Integer, primary_key=True)
    booking_id = db.Column(db.Integer, db.ForeignKey("bookings.id"), nullable=False, unique=True)
    # The examiner who saved the evaluation (the slot's examiner at that time).
    examiner_id = db.Column(db.Integer, db.ForeignKey("users.id"), index=True)
    total_marks = db.Column(db.Float)
    remarks = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="draft")
    # Absent students are submitted with 0 for every criterion.
    is_absent = db.Column(db.Boolean, nullable=False, default=False)
    evaluated_at = db.Column(db.DateTime)
    published_at = db.Column(db.DateTime)

    booking = db.relationship("Booking", back_populates="evaluation")
    examiner = db.relationship("User", foreign_keys=[examiner_id])
    scores = db.relationship(
        "EvaluationScore", back_populates="evaluation", cascade="all, delete-orphan"
    )

    def validate_integrity(self, session):
        if self.total_marks is None:
            return
        booking = _related(self, session, "booking", "booking_id", Booking)
        slot = booking.resolved_slot(session) if booking else None
        exam = session.get(Examination, slot.examination_id) if slot else None
        if exam is not None and self.total_marks > exam.maximum_marks:
            raise ValueError("Total marks cannot exceed the examination's maximum marks.")


class EvaluationScore(db.Model):
    __tablename__ = "evaluation_scores"
    __table_args__ = (
        UniqueConstraint("evaluation_id", "rubric_criterion_id", name="uq_scores_eval_criterion"),
        CheckConstraint("marks_awarded >= 0", name="ck_scores_non_negative"),
    )

    id = db.Column(db.Integer, primary_key=True)
    evaluation_id = db.Column(
        db.Integer, db.ForeignKey("evaluations.id"), nullable=False, index=True
    )
    rubric_criterion_id = db.Column(
        db.Integer, db.ForeignKey("rubric_criteria.id"), nullable=False, index=True
    )
    marks_awarded = db.Column(db.Float, nullable=False)

    evaluation = db.relationship("Evaluation", back_populates="scores")
    rubric_criterion = db.relationship("RubricCriterion", back_populates="scores")

    @validates("marks_awarded")
    def _validate_marks(self, key, value):
        if value is None or value < 0:
            raise ValueError("Marks awarded cannot be negative.")
        return value

    def validate_integrity(self, session):
        criterion = _related(self, session, "rubric_criterion", "rubric_criterion_id", RubricCriterion)
        if criterion is None:
            return
        if self.marks_awarded > criterion.maximum_marks:
            raise ValueError("Marks awarded cannot exceed the criterion's maximum marks.")
        evaluation = _related(self, session, "evaluation", "evaluation_id", Evaluation)
        booking = _related(evaluation, session, "booking", "booking_id", Booking) if evaluation else None
        # A brand-new booking has no examination_id until flush, so use its slot.
        slot = booking.resolved_slot(session) if booking else None
        if slot is not None and slot.examination_id != criterion.examination_id:
            raise ValueError("Rubric criterion belongs to a different examination.")


EXPORT_STATUSES = ("pending", "running", "done", "failed")


class ExportJob(db.Model):
    """A user-triggered background export (examination history as CSV)."""

    __tablename__ = "export_jobs"
    __table_args__ = (CheckConstraint(_in("status", EXPORT_STATUSES), name="ck_export_jobs_status"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="pending")
    task_id = db.Column(db.String(64))
    file_name = db.Column(db.String(255))
    row_count = db.Column(db.Integer)
    error = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime)

    user = db.relationship("User")


class WaitlistEntry(db.Model):
    """A student waiting for a seat in a full slot. The oldest entry (lowest id) is booked first."""

    __tablename__ = "waitlist_entries"
    __table_args__ = (UniqueConstraint("slot_id", "student_id", name="uq_waitlist_slot_student"),)

    id = db.Column(db.Integer, primary_key=True)
    slot_id = db.Column(db.Integer, db.ForeignKey("examination_slots.id"), nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    slot = db.relationship("ExaminationSlot", back_populates="waitlist_entries")
    student = db.relationship("User")

    def validate_integrity(self, session):
        student = _related(self, session, "student", "student_id", User)
        if student is None or student.role != ROLE_STUDENT:
            raise ValueError("Only students can join a waitlist.")


class AuditLog(db.Model):
    """Activity log: one row for every successful change made through the Admin API."""

    __tablename__ = "audit_logs"

    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    action = db.Column(db.String(60), nullable=False, index=True)
    path = db.Column(db.String(255), nullable=False)
    details = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    actor = db.relationship("User")


class RevokedToken(db.Model):
    """A logged-out JWT, kept until it would have expired anyway.

    Stored here rather than in Redis so a Redis restart cannot bring it back to life.
    """

    __tablename__ = "revoked_tokens"

    jti = db.Column(db.String(36), primary_key=True)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)


@event.listens_for(Session, "before_flush")
def _validate_before_flush(session, flush_context, instances):
    for obj in list(session.new) + list(session.dirty):
        validate = getattr(obj, "validate_integrity", None)
        if validate is not None:
            validate(session)
