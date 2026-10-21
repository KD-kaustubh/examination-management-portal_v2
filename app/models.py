"""Database models for the Examination Management Portal.

Datetime convention: every DateTime column stores *naive UTC* values produced
by ``utcnow()``. SQLite has no timezone-aware type, so we keep one convention
everywhere and convert to local time only when displaying.

Enumerated fields are stored as short strings and guarded by CHECK
constraints, so invalid values are rejected by the database itself.

Rules that need data from other rows (user roles, marks against a criterion's
maximum, etc.) cannot be expressed as SQLite CHECK constraints. Those are
enforced in ``validate_integrity()`` methods, which run automatically before
every flush (see ``_validate_before_flush`` at the bottom of this module).
"""

from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, event, inspect, text
from sqlalchemy.orm import Session, validates
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _related(obj, session, relationship, fk_column, model):
    """Return the related object, using whichever side was changed.

    If only the foreign-key id was changed, the loaded relationship still
    points at the old object, so we must look the new id up instead.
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

APPROVAL_STATUSES = ("pending", "approved", "rejected")
COURSE_STATUSES = ("active", "archived")
EXAM_STATUSES = ("draft", "slot_creation", "booking_open", "closed", "completed")
SLOT_STATUSES = ("open", "closed", "cancelled")

BOOKING_BOOKED = "booked"
BOOKING_COMPLETED = "completed"
BOOKING_CANCELLED = "cancelled"
BOOKING_STATUSES = (BOOKING_BOOKED, BOOKING_COMPLETED, BOOKING_CANCELLED)
# Any booking that is not cancelled counts as "active": it holds a seat and
# blocks the student from booking another slot of the same examination.
ACTIVE_BOOKING_SQL = f"status != '{BOOKING_CANCELLED}'"

EVALUATION_STATUSES = ("draft", "submitted", "published")


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(_in("role", ROLES), name="ck_users_role"),
        # Approval status applies to examiners only.
        CheckConstraint(
            f"(role = '{ROLE_EXAMINER}' AND {_in('approval_status', APPROVAL_STATUSES)})"
            f" OR (role != '{ROLE_EXAMINER}' AND approval_status IS NULL)",
            name="ck_users_approval_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), nullable=False, unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    # Overrides UserMixin.is_active, so Flask-Login refuses inactive accounts.
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    approval_status = db.Column(db.String(20))
    department = db.Column(db.String(120))
    phone = db.Column(db.String(30))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    examiner_assignments = db.relationship("ExaminerAssignment", back_populates="examiner")
    slots = db.relationship("ExaminationSlot", back_populates="examiner")
    bookings = db.relationship("Booking", back_populates="student")

    def __init__(self, **kwargs):
        password = kwargs.pop("password", None)
        if kwargs.get("role") == ROLE_EXAMINER and "approval_status" not in kwargs:
            kwargs["approval_status"] = "pending"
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

    def set_password(self, password):
        if not password:
            raise ValueError("Password must not be empty.")
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        return self.role == ROLE_ADMIN

    @property
    def is_examiner(self):
        return self.role == ROLE_EXAMINER

    @property
    def is_student(self):
        return self.role == ROLE_STUDENT

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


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
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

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
    status = db.Column(db.String(20), nullable=False, default="open")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    examination = db.relationship("Examination", back_populates="slots")
    examiner = db.relationship("User", back_populates="slots")
    bookings = db.relationship("Booking", back_populates="slot")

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
        # examination_id is copied from the slot so the one-active-booking rule
        # can be a database index. This composite key is the only link to the
        # slot and guarantees examination_id matches the slot's examination.
        ForeignKeyConstraint(
            ["slot_id", "examination_id"],
            ["examination_slots.id", "examination_slots.examination_id"],
            name="fk_bookings_slot_exam",
        ),
        # At most one non-cancelled booking per student per examination.
        # Cancelled rows are ignored, so booking history is kept.
        Index(
            "uq_bookings_one_active_per_exam",
            "student_id",
            "examination_id",
            unique=True,
            sqlite_where=text(ACTIVE_BOOKING_SQL),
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

    student = db.relationship("User", back_populates="bookings")
    # Setting `slot` fills in both slot_id and examination_id.
    slot = db.relationship("ExaminationSlot", back_populates="bookings")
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
    total_marks = db.Column(db.Float)
    remarks = db.Column(db.Text)
    status = db.Column(db.String(20), nullable=False, default="draft")
    evaluated_at = db.Column(db.DateTime)
    published_at = db.Column(db.DateTime)

    booking = db.relationship("Booking", back_populates="evaluation")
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


@event.listens_for(Session, "before_flush")
def _validate_before_flush(session, flush_context, instances):
    for obj in list(session.new) + list(session.dirty):
        validate = getattr(obj, "validate_integrity", None)
        if validate is not None:
            validate(session)
