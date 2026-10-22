import math
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlsplit

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError, OperationalError
from wtforms import (
    DateField,
    DateTimeLocalField,
    FloatField,
    IntegerField,
    PasswordField,
    SelectField,
    StringField,
    SubmitField,
    TextAreaField,
    TimeField,
)
from wtforms.validators import (
    DataRequired,
    EqualTo,
    InputRequired,
    Length,
    NumberRange,
    Optional,
    Regexp,
    ValidationError,
)

from backend.models import (
    BOOKING_BOOKED,
    BOOKING_CANCELLED,
    BOOKING_COMPLETED,
    COURSE_STATUSES,
    EXAM_STATUSES,
    ROLE_ADMIN,
    ROLE_EXAMINER,
    ROLE_STUDENT,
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

main = Blueprint("main", __name__)

# Admin accounts are only ever created by `flask init-db`.
REGISTRATION_ROLES = (ROLE_STUDENT, ROLE_EXAMINER)

DASHBOARDS = {
    ROLE_ADMIN: "main.admin_dashboard",
    ROLE_EXAMINER: "main.examiner_dashboard",
    ROLE_STUDENT: "main.student_dashboard",
}

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def strip_text(value):
    return value.strip() if isinstance(value, str) else value


class RegistrationForm(FlaskForm):
    name = StringField("Full name", validators=[DataRequired(), Length(max=120)])
    email = StringField(
        "Email",
        validators=[DataRequired(), Length(max=255), Regexp(EMAIL_PATTERN, message="Enter a valid email address.")],
    )
    role = SelectField(
        "Register as",
        choices=[(ROLE_STUDENT, "Student"), (ROLE_EXAMINER, "Examiner")],
        validators=[DataRequired()],
    )
    department = StringField("Department", validators=[Optional(), Length(max=120)])
    phone = StringField(
        "Phone",
        validators=[
            Optional(),
            Regexp(r"^[0-9+()\- ]{7,20}$", message="Use 7-20 digits, spaces, +, - or brackets."),
        ],
    )
    password = PasswordField("Password", validators=[DataRequired(), Length(min=8, max=128)])
    confirm_password = PasswordField(
        "Confirm password",
        validators=[DataRequired(), EqualTo("password", message="Passwords must match.")],
    )
    submit = SubmitField("Register")


class LoginForm(FlaskForm):
    email = StringField("Email", validators=[DataRequired(), Length(max=255)])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Log in")


class CourseForm(FlaskForm):
    code = StringField(
        "Course code",
        filters=[strip_text],
        validators=[
            DataRequired(),
            Length(max=20),
            Regexp(r"^[A-Za-z0-9_-]+$", message="Use letters, digits, - or _ only."),
        ],
    )
    name = StringField("Course name", filters=[strip_text], validators=[DataRequired(), Length(max=200)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=2000)])
    status = SelectField(
        "Status",
        choices=[(s, s.capitalize()) for s in COURSE_STATUSES],
        validators=[DataRequired()],
    )
    submit = SubmitField("Save course")


WINDOW_FIELDS = ("slot_creation_start", "slot_creation_end", "booking_start", "booking_end")
DATETIME_FORMAT = "%Y-%m-%dT%H:%M"


class ExaminationForm(FlaskForm):
    course_id = SelectField("Course", coerce=int, validators=[DataRequired()])
    name = StringField("Examination name", filters=[strip_text], validators=[DataRequired(), Length(max=200)])
    exam_type = StringField(
        "Examination type", filters=[strip_text], validators=[DataRequired(), Length(max=50)]
    )
    # InputRequired, not DataRequired, so 0 gets a range error instead of "required".
    duration_minutes = IntegerField("Duration (minutes)", validators=[InputRequired(), NumberRange(min=1)])
    maximum_marks = FloatField("Maximum marks", validators=[InputRequired()])
    slot_creation_start = DateTimeLocalField("Slot creation opens", format=DATETIME_FORMAT, validators=[Optional()])
    slot_creation_end = DateTimeLocalField("Slot creation closes", format=DATETIME_FORMAT, validators=[Optional()])
    booking_start = DateTimeLocalField("Booking opens", format=DATETIME_FORMAT, validators=[Optional()])
    booking_end = DateTimeLocalField("Booking closes", format=DATETIME_FORMAT, validators=[Optional()])
    status = SelectField(
        "Status",
        choices=[(s, s.replace("_", " ").capitalize()) for s in EXAM_STATUSES],
        validators=[DataRequired()],
    )
    submit = SubmitField("Save examination")

    def validate_maximum_marks(self, field):
        if field.data is not None and field.data <= 0:
            raise ValidationError("Maximum marks must be greater than 0.")

    def validate(self, extra_validators=None):
        """Field checks first, then the rules that compare several fields."""
        if not super().validate(extra_validators):
            return False
        ok = True
        windows = [
            ("Slot creation", self.slot_creation_start, self.slot_creation_end),
            ("Booking", self.booking_start, self.booking_end),
        ]
        for label, start, end in windows:
            if bool(start.data) != bool(end.data):
                end.errors.append(f"{label} window needs both an opening and a closing time.")
                ok = False
            elif start.data and end.data <= start.data:
                end.errors.append(f"{label} must close after it opens.")
                ok = False
        if ok and self.booking_start.data and self.slot_creation_end.data:
            if self.booking_start.data < self.slot_creation_end.data:
                self.booking_start.errors.append("Booking cannot open before slot creation closes.")
                ok = False

        # A status past draft needs the windows that stage depends on.
        has_slot_window = self.slot_creation_start.data is not None
        has_booking_window = self.booking_start.data is not None
        if self.status.data == "slot_creation" and not has_slot_window:
            self.status.errors.append("Set the slot creation window before using this status.")
            ok = False
        elif self.status.data in ("booking_open", "closed", "completed") and not (
            has_slot_window and has_booking_window
        ):
            self.status.errors.append("Set both windows before using this status.")
            ok = False
        return ok


class CriterionForm(FlaskForm):
    criterion_name = StringField("Criterion", filters=[strip_text], validators=[DataRequired(), Length(max=200)])
    maximum_marks = FloatField("Maximum marks", validators=[InputRequired()])
    weightage = FloatField("Weightage (%)", validators=[InputRequired()])
    description = TextAreaField("Description", validators=[Optional(), Length(max=2000)])
    submit = SubmitField("Save criterion")

    def validate_maximum_marks(self, field):
        if field.data is not None and field.data <= 0:
            raise ValidationError("Maximum marks must be greater than 0.")

    def validate_weightage(self, field):
        if field.data is not None and not 0 < field.data <= 100:
            raise ValidationError("Weightage must be greater than 0 and at most 100.")


class AssignExaminerForm(FlaskForm):
    examiner_id = SelectField("Examiner", coerce=int, validators=[DataRequired()])
    submit = SubmitField("Assign")


class SlotForm(FlaskForm):
    # Slot date and times are local wall-clock values (IST by default), not UTC.
    exam_date = DateField("Date", validators=[InputRequired()])
    start_time = TimeField("Start time", validators=[InputRequired()])
    end_time = TimeField("End time", validators=[InputRequired()])
    capacity = IntegerField("Capacity (students)", validators=[InputRequired(), NumberRange(min=1)])
    submit = SubmitField("Save slot")


def local_to_utc(value):
    offset = timedelta(minutes=current_app.config["TIMEZONE_OFFSET_MINUTES"])
    return value - offset if value is not None else None


def utc_to_local(value):
    offset = timedelta(minutes=current_app.config["TIMEZONE_OFFSET_MINUTES"])
    return value + offset if value is not None else None


@main.app_template_filter("local_dt")
def local_dt_filter(value):
    if value is None:
        return "—"
    return utc_to_local(value).strftime("%d %b %Y, %H:%M")


def dashboard_url(user):
    return url_for(DASHBOARDS[user.role])


def login_block_reason(user):
    """Return why this account may not log in, or None if it may."""
    if not user.is_active:
        return "This account has been deactivated. Contact the Admin."
    if user.role == ROLE_EXAMINER and user.approval_status != "approved":
        if user.approval_status == "rejected":
            return "Your examiner registration was rejected. Contact the Admin."
        return "Your examiner account is awaiting Admin approval."
    return None


def is_safe_next_url(target):
    """Allow only same-site paths such as /student/dashboard."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return False
    # Browsers treat backslashes as slashes and drop control characters, so
    # "/\evil.com" or "/\t/evil.com" could still reach another site.
    if "\\" in target or any(ord(ch) < 32 for ch in target):
        return False
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc


def role_required(role):
    """Allow the view only for logged-in users with the given role."""

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            # Re-check on every request so a deactivated or un-approved
            # account loses access even if it still has a session.
            reason = login_block_reason(current_user)
            if reason:
                logout_user()
                flash(reason, "danger")
                return redirect(url_for("main.login"))
            if current_user.role != role:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


@main.get("/health")
def health():
    return jsonify(status="ok")


@main.get("/")
def index():
    if current_user.is_authenticated:
        return redirect(dashboard_url(current_user))
    return redirect(url_for("main.login"))


@main.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        flash("You are already logged in.", "info")
        return redirect(dashboard_url(current_user))

    form = RegistrationForm()
    if form.validate_on_submit():
        role = form.role.data
        # The select field already limits choices; this is the explicit allowlist.
        if role not in REGISTRATION_ROLES:
            abort(400)

        email = form.email.data.strip().lower()
        if User.query.filter_by(email=email).first() is not None:
            form.email.errors.append("An account with this email already exists.")
        else:
            try:
                user = User(
                    name=form.name.data.strip(),
                    email=email,
                    password=form.password.data,
                    role=role,
                    department=(form.department.data or "").strip() or None,
                    phone=(form.phone.data or "").strip() or None,
                )
                db.session.add(user)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                form.email.errors.append("An account with this email already exists.")
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "danger")
            else:
                if role == ROLE_EXAMINER:
                    flash("Registration successful. You can log in once the Admin approves your account.", "success")
                else:
                    flash("Registration successful. Please log in.", "success")
                return redirect(url_for("main.login"))

    return render_template("register.html", form=form)


@main.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(dashboard_url(current_user))

    form = LoginForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter_by(email=email).first()

        if user is None or not user.check_password(form.password.data):
            # Same message for both cases so the form does not reveal which emails exist.
            flash("Invalid email or password.", "danger")
        else:
            reason = login_block_reason(user)
            if reason:
                flash(reason, "warning")
            elif not login_user(user):
                flash("This account cannot log in right now.", "danger")
            else:
                flash(f"Welcome, {user.name}.", "success")
                next_url = request.args.get("next")
                if is_safe_next_url(next_url):
                    return redirect(next_url)
                return redirect(dashboard_url(user))

    return render_template("login.html", form=form)


@main.post("/logout")
@login_required
def logout():
    logout_user()
    flash("You have been logged out.", "info")
    return redirect(url_for("main.login"))


@main.get("/admin/dashboard")
@role_required(ROLE_ADMIN)
def admin_dashboard():
    pending_count = User.query.filter_by(role=ROLE_EXAMINER, approval_status="pending").count()
    course_count = Course.query.count()
    exam_count = Examination.query.count()
    return render_template(
        "admin_dashboard.html", pending_count=pending_count, course_count=course_count, exam_count=exam_count
    )


@main.get("/admin/examiners")
@role_required(ROLE_ADMIN)
def admin_examiners():
    examiners = User.query.filter_by(role=ROLE_EXAMINER).order_by(User.created_at, User.id).all()
    pending = [e for e in examiners if e.approval_status == "pending"]
    reviewed = [e for e in examiners if e.approval_status != "pending"]
    return render_template("admin_examiners.html", pending=pending, reviewed=reviewed)


def active_booking_count_for_examiner(examiner):
    """Non-cancelled (booked or completed) bookings in this examiner's slots."""
    return (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(ExaminationSlot.examiner_id == examiner.id, Booking.status != BOOKING_CANCELLED)
        .count()
    )


def set_examiner_status(user_id, status):
    """Approve or reject one examiner; any other account is refused."""
    user = db.session.get(User, user_id)
    if user is None or user.role != ROLE_EXAMINER:
        flash("Examiner not found.", "danger")
    elif user.approval_status == status:
        flash(f"{user.name} is already {status}.", "info")
    else:
        # Rejecting would lock them out, leaving their booked students without an examiner.
        blocking = active_booking_count_for_examiner(user) if status == "rejected" else 0
        if blocking:
            flash(
                f"{user.name} has {blocking} active booking(s) in their slots and cannot be rejected.",
                "warning",
            )
        else:
            user.approval_status = status
            db.session.commit()
            flash(f"{user.name} has been {status}.", "success")
    return redirect(url_for("main.admin_examiners"))


@main.post("/admin/examiners/<int:user_id>/approve")
@role_required(ROLE_ADMIN)
def approve_examiner(user_id):
    return set_examiner_status(user_id, "approved")


@main.post("/admin/examiners/<int:user_id>/reject")
@role_required(ROLE_ADMIN)
def reject_examiner(user_id):
    return set_examiner_status(user_id, "rejected")


@main.get("/examiner/dashboard")
@role_required(ROLE_EXAMINER)
def examiner_dashboard():
    assignments = (
        ExaminerAssignment.query.filter_by(examiner_id=current_user.id)
        .join(Examination)
        .join(Course)
        .order_by(Course.code, Examination.name)
        .all()
    )
    rows = []
    for assignment in assignments:
        exam = assignment.examination
        my_slots = (
            ExaminationSlot.query.filter_by(examination_id=exam.id, examiner_id=current_user.id)
            .filter(ExaminationSlot.status != "cancelled")
            .count()
        )
        rows.append({"exam": exam, "window": slot_window_state(exam), "my_slots": my_slots})
    return render_template("examiner_dashboard.html", rows=rows)


@main.get("/student/dashboard")
@role_required(ROLE_STUDENT)
def student_dashboard():
    upcoming, _history = student_bookings_split()
    return render_template(
        "student_dashboard.html",
        upcoming=upcoming,
        cancellable_ids=cancellable_booking_ids(upcoming),
        open_exam_count=len(bookable_examinations()),
        result_count=published_results_query().count(),
    )


@main.get("/admin/courses")
@role_required(ROLE_ADMIN)
def admin_courses():
    courses = Course.query.order_by(Course.code).all()
    return render_template("admin_courses.html", courses=courses)


def save_course(form, course):
    """Copy form data onto the course and commit. Returns True on success."""
    code = form.code.data.strip().upper()
    # Check before assigning, so autoflush cannot hit the unique constraint first.
    duplicate = Course.query.filter(Course.code == code, Course.id != course.id).first()
    if duplicate is not None:
        form.code.errors.append(f"Course code {code} is already in use.")
        return False

    course.code = code
    course.name = form.name.data.strip()
    course.description = (form.description.data or "").strip() or None
    course.status = form.status.data
    try:
        db.session.add(course)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        form.code.errors.append(f"Course code {code} is already in use.")
        return False
    except ValueError as exc:
        db.session.rollback()
        form.code.errors.append(str(exc))
        return False
    return True


@main.route("/admin/courses/new", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def create_course():
    form = CourseForm()
    if form.validate_on_submit() and save_course(form, Course()):
        flash(f"Course {form.code.data.strip().upper()} created.", "success")
        return redirect(url_for("main.admin_courses"))
    return render_template("course_form.html", form=form, course=None)


@main.route("/admin/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_course(course_id):
    course = db.get_or_404(Course, course_id)
    form = CourseForm(obj=course)
    if form.validate_on_submit() and save_course(form, course):
        flash(f"Course {course.code} updated.", "success")
        return redirect(url_for("main.admin_courses"))
    return render_template("course_form.html", form=form, course=course)


@main.get("/admin/examinations")
@role_required(ROLE_ADMIN)
def admin_examinations():
    examinations = (
        Examination.query.join(Course).order_by(Course.code, Examination.created_at, Examination.id).all()
    )
    return render_template("admin_examinations.html", examinations=examinations)


def course_choices(current_course=None):
    """Active courses, plus the examination's current course even if archived."""
    courses = Course.query.filter_by(status="active").order_by(Course.code).all()
    if current_course is not None and current_course not in courses:
        courses.append(current_course)
    return [(c.id, f"{c.code} - {c.name}" + (" (archived)" if c.status != "active" else "")) for c in courses]


# Once marking has started, these fields are fixed so existing bookings and
# evaluation totals stay valid.
FIELDS_LOCKED_BY_EVALUATIONS = ("course_id", "duration_minutes", "maximum_marks", "booking_start", "booking_end")


def field_changed(form, exam, name):
    """Compare a submitted value with the stored one (windows in UTC, to the minute like the form)."""
    new, old = getattr(form, name).data, getattr(exam, name)
    if name in WINDOW_FIELDS:
        new = local_to_utc(new)
        old = old.replace(second=0, microsecond=0) if old is not None else None
    return new != old


def save_examination(form, exam):
    """Copy form data onto the examination and commit. Returns True on success."""
    locked = exam.id is not None and exam_has_evaluations(exam)
    if locked:
        changed = [n for n in FIELDS_LOCKED_BY_EVALUATIONS if field_changed(form, exam, n)]
        for name in changed:
            getattr(form, name).errors.append("This cannot be changed once evaluations have started.")
        if changed:
            return False

    course = db.session.get(Course, form.course_id.data)
    # New examinations may only use active courses; an existing one may keep its course.
    if course is None or (course.status != "active" and course.id != exam.course_id):
        form.course_id.errors.append("Choose an active course.")
        return False

    exam.name = form.name.data
    exam.exam_type = form.exam_type.data
    exam.status = form.status.data
    for name in ("slot_creation_start", "slot_creation_end"):
        setattr(exam, name, local_to_utc(getattr(form, name).data))
    if not locked:  # locked fields were checked above and stay exactly as stored
        exam.course = course
        exam.duration_minutes = form.duration_minutes.data
        exam.maximum_marks = form.maximum_marks.data
        exam.booking_start = local_to_utc(form.booking_start.data)
        exam.booking_end = local_to_utc(form.booking_end.data)
    try:
        db.session.add(exam)
        db.session.commit()
    except (IntegrityError, ValueError) as exc:
        db.session.rollback()
        flash(f"Could not save the examination: {exc}", "danger")
        return False
    return True


@main.route("/admin/examinations/new", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def create_examination():
    form = ExaminationForm()
    form.course_id.choices = course_choices()
    if form.validate_on_submit() and save_examination(form, Examination()):
        flash(f"Examination {form.name.data} created.", "success")
        return redirect(url_for("main.admin_examinations"))
    return render_template("examination_form.html", form=form, exam=None)


@main.route("/admin/examinations/<int:exam_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_examination(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    if request.method == "POST" and exam.results_published:
        flash("Results are published, so this examination can no longer be edited.", "warning")
        return redirect(url_for("main.edit_examination", exam_id=exam.id))
    form = ExaminationForm(obj=exam)
    form.course_id.choices = course_choices(exam.course)
    if request.method == "GET":
        # The form shows local time; the database holds UTC.
        for name in WINDOW_FIELDS:
            getattr(form, name).data = utc_to_local(getattr(exam, name))
    if form.validate_on_submit() and save_examination(form, exam):
        flash(f"Examination {exam.name} updated.", "success")
        return redirect(url_for("main.admin_examinations"))

    assigned_ids = {a.examiner_id for a in exam.examiner_assignments}
    assign_form = AssignExaminerForm(formdata=None)
    assign_form.examiner_id.choices = [
        (e.id, f"{e.name} ({e.email})") for e in eligible_examiners() if e.id not in assigned_ids
    ]
    assignments = sorted(exam.examiner_assignments, key=lambda a: a.examiner.name.lower())
    slot_counts = {
        a.examiner_id: ExaminationSlot.query.filter_by(examination_id=exam.id, examiner_id=a.examiner_id).count()
        for a in assignments
    }
    criteria = sorted(exam.rubric_criteria, key=lambda c: c.id)
    return render_template(
        "examination_form.html",
        form=form,
        exam=exam,
        assign_form=assign_form,
        assignments=assignments,
        slot_counts=slot_counts,
        criteria=criteria,
        criterion_form=CriterionForm(formdata=None, prefix="criterion"),
        rubric_total=total_weightage(exam),
        rubric_locked=rubric_locked(exam),
        has_evaluations=exam_has_evaluations(exam),
    )


def eligible_examiners():
    """Examiners who may be assigned: approved and active."""
    return (
        User.query.filter_by(role=ROLE_EXAMINER, approval_status="approved", is_active=True)
        .order_by(User.name)
        .all()
    )


@main.post("/admin/examinations/<int:exam_id>/examiners")
@role_required(ROLE_ADMIN)
def assign_examiner(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    back = redirect(url_for("main.edit_examination", exam_id=exam.id))

    form = AssignExaminerForm()
    form.examiner_id.choices = [(e.id, e.name) for e in eligible_examiners()]
    if not form.validate_on_submit():
        flash("Choose an approved, active examiner.", "danger")
        return back

    examiner = db.session.get(User, form.examiner_id.data)
    if ExaminerAssignment.query.filter_by(examination_id=exam.id, examiner_id=examiner.id).first():
        flash(f"{examiner.name} is already assigned to this examination.", "info")
        return back

    try:
        db.session.add(ExaminerAssignment(examination=exam, examiner=examiner))
        db.session.commit()
    except IntegrityError:
        # Another request assigned them at the same moment.
        db.session.rollback()
        flash(f"{examiner.name} is already assigned to this examination.", "info")
        return back
    except ValueError as exc:
        db.session.rollback()
        flash(str(exc), "danger")
        return back
    flash(f"{examiner.name} assigned to {exam.name}.", "success")
    return back


@main.post("/admin/examinations/<int:exam_id>/examiners/<int:user_id>/remove")
@role_required(ROLE_ADMIN)
def unassign_examiner(exam_id, user_id):
    exam = db.get_or_404(Examination, exam_id)
    back = redirect(url_for("main.edit_examination", exam_id=exam.id))

    assignment = ExaminerAssignment.query.filter_by(examination_id=exam.id, examiner_id=user_id).first()
    if assignment is None:
        flash("That examiner is not assigned to this examination.", "info")
        return back

    # Slots (even cancelled ones) are history, so they keep the assignment in place.
    slot_count = ExaminationSlot.query.filter_by(examination_id=exam.id, examiner_id=user_id).count()
    if slot_count:
        flash(
            f"{assignment.examiner.name} has {slot_count} slot(s) for this examination and cannot be unassigned.",
            "warning",
        )
        return back

    name = assignment.examiner.name
    db.session.delete(assignment)
    db.session.commit()
    flash(f"{name} unassigned from {exam.name}.", "success")
    return back


def window_state(start, end):
    """Where "now" sits relative to a window stored in UTC."""
    if start is None or end is None:
        return "not_set"
    now = utcnow()
    if now < start:
        return "upcoming"
    if now > end:
        return "closed"
    return "open"


def slot_window_state(exam):
    return window_state(exam.slot_creation_start, exam.slot_creation_end)


def slot_window_message(exam):
    state = slot_window_state(exam)
    if state == "not_set":
        return "Slot creation is not available: the Admin has not set a slot-creation window."
    if state == "upcoming":
        return f"Slot creation opens on {local_dt_filter(exam.slot_creation_start)}."
    return f"Slot creation closed on {local_dt_filter(exam.slot_creation_end)}."


def assigned_examination_or_404(exam_id):
    """The examination if the current examiner is assigned to it; 404 otherwise."""
    assignment = ExaminerAssignment.query.filter_by(
        examination_id=exam_id, examiner_id=current_user.id
    ).first_or_404()
    return assignment.examination


def own_slot_or_404(slot_id):
    return ExaminationSlot.query.filter_by(id=slot_id, examiner_id=current_user.id).first_or_404()


def minutes_between(start, end):
    return (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)


def save_slot(form, exam, slot):
    """Check the slot rules, then save. Returns True on success."""
    exam_date, start, end = form.exam_date.data, form.start_time.data, form.end_time.data
    local_now = utc_to_local(utcnow())
    ok = True
    if exam_date < local_now.date():
        form.exam_date.errors.append("Choose today or a future date.")
        ok = False
    elif exam_date == local_now.date() and start < local_now.time().replace(second=0, microsecond=0):
        form.start_time.errors.append("For today, choose a start time that has not passed yet.")
        ok = False
    if end <= start:
        form.end_time.errors.append("End time must be after the start time.")
        ok = False
    elif minutes_between(start, end) < exam.duration_minutes:
        form.end_time.errors.append(
            f"The slot must be at least {exam.duration_minutes} minutes long (the examination duration)."
        )
        ok = False
    if slot.id is not None:
        booked = slot.active_booking_count()
        if form.capacity.data < booked:
            form.capacity.errors.append(f"{booked} student(s) already booked; capacity cannot be lower than that.")
            ok = False
        # Booked students chose this date and time, so it must not move under them.
        moved = (exam_date, start, end) != (slot.exam_date, slot.start_time, slot.end_time)
        if booked and moved:
            form.exam_date.errors.append(
                f"{booked} student(s) already booked; the date and times cannot be changed. "
                "Only capacity can be edited."
            )
            ok = False
    if not ok:
        return False

    # Two time ranges overlap when each starts before the other ends.
    overlap = ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == current_user.id,
        ExaminationSlot.exam_date == exam_date,
        ExaminationSlot.status != "cancelled",
        ExaminationSlot.id != slot.id,
        ExaminationSlot.start_time < end,
        ExaminationSlot.end_time > start,
    ).first()
    if overlap is not None:
        form.start_time.errors.append(
            f"Overlaps your {overlap.start_time:%H:%M}-{overlap.end_time:%H:%M} slot "
            f"for {overlap.examination.name} on this date."
        )
        return False

    slot.examination_id = exam.id
    slot.examiner_id = current_user.id
    slot.exam_date = exam_date
    slot.start_time = start
    slot.end_time = end
    slot.capacity = form.capacity.data
    try:
        db.session.add(slot)
        db.session.commit()
    except (IntegrityError, ValueError) as exc:
        db.session.rollback()
        flash(f"Could not save the slot: {exc}", "danger")
        return False
    return True


@main.get("/examiner/examinations/<int:exam_id>/slots")
@role_required(ROLE_EXAMINER)
def examiner_slots(exam_id):
    exam = assigned_examination_or_404(exam_id)
    slots = (
        ExaminationSlot.query.filter_by(examination_id=exam.id, examiner_id=current_user.id)
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)
        .all()
    )
    window = slot_window_state(exam)
    message = None if window == "open" else slot_window_message(exam)
    return render_template("examiner_slots.html", exam=exam, slots=slots, window=window, window_message=message)


@main.route("/examiner/examinations/<int:exam_id>/slots/new", methods=["GET", "POST"])
@role_required(ROLE_EXAMINER)
def create_slot(exam_id):
    exam = assigned_examination_or_404(exam_id)
    if slot_window_state(exam) != "open":
        flash(slot_window_message(exam), "warning")
        return redirect(url_for("main.examiner_slots", exam_id=exam.id))

    form = SlotForm()
    if form.validate_on_submit() and save_slot(form, exam, ExaminationSlot()):
        flash("Slot created.", "success")
        return redirect(url_for("main.examiner_slots", exam_id=exam.id))
    return render_template("slot_form.html", form=form, exam=exam, slot=None)


@main.route("/examiner/slots/<int:slot_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_EXAMINER)
def edit_slot(slot_id):
    slot = own_slot_or_404(slot_id)
    exam = slot.examination
    back = redirect(url_for("main.examiner_slots", exam_id=exam.id))
    if slot.status == "cancelled":
        flash("Cancelled slots cannot be edited.", "info")
        return back
    if slot_window_state(exam) != "open":
        flash(slot_window_message(exam), "warning")
        return back

    form = SlotForm(obj=slot)
    if form.validate_on_submit() and save_slot(form, exam, slot):
        flash("Slot updated.", "success")
        return back
    return render_template("slot_form.html", form=form, exam=exam, slot=slot)


@main.post("/examiner/slots/<int:slot_id>/cancel")
@role_required(ROLE_EXAMINER)
def cancel_slot(slot_id):
    slot = own_slot_or_404(slot_id)
    back = redirect(url_for("main.examiner_slots", exam_id=slot.examination_id))
    if slot.status == "cancelled":
        flash("This slot is already cancelled.", "info")
        return back

    # Never strand booked students: a slot with active bookings stays as it is.
    booked = slot.active_booking_count()
    if booked:
        flash(
            f"This slot has {booked} active booking(s), so it cannot be cancelled. "
            "Those bookings must be cancelled first.",
            "warning",
        )
        return back

    slot.status = "cancelled"
    db.session.commit()
    flash("Slot cancelled.", "success")
    return back


# Student booking. Slot dates and times are local (IST) wall-clock values;
# booking windows are stored in UTC like every other DateTime column.


def now_local():
    return utc_to_local(utcnow())


def slot_start_local(slot):
    return datetime.combine(slot.exam_date, slot.start_time)


def slot_has_started(slot):
    return slot_start_local(slot) <= now_local()


def booking_window_state(exam):
    return window_state(exam.booking_start, exam.booking_end)


def booking_window_message(exam):
    state = booking_window_state(exam)
    if state == "not_set":
        return "Booking is not open for this examination."
    if state == "upcoming":
        return f"Booking opens on {local_dt_filter(exam.booking_start)}."
    return f"Booking closed on {local_dt_filter(exam.booking_end)}."


def is_bookable_examination(exam):
    return exam.course.status == "active" and booking_window_state(exam) == "open"


def bookable_examinations():
    """Examinations of active courses whose booking window is open right now."""
    now = utcnow()
    return (
        Examination.query.join(Course)
        .filter(
            Course.status == "active",
            Examination.booking_start <= now,
            Examination.booking_end >= now,
        )
        .order_by(Course.code, Examination.name)
        .all()
    )


def active_booking_for(exam_id):
    """The current student's non-cancelled booking for an examination, if any."""
    return Booking.query.filter(
        Booking.student_id == current_user.id,
        Booking.examination_id == exam_id,
        Booking.status != BOOKING_CANCELLED,
    ).first()


def booking_block_reason(slot):
    """Why the current student cannot book this slot, or None if they can."""
    exam = slot.examination
    if exam.course.status != "active":
        return "This examination's course has been archived, so it cannot be booked."
    if booking_window_state(exam) != "open":
        return booking_window_message(exam)
    if slot.status != "open" or login_block_reason(slot.examiner) is not None:
        # A slot is only usable while its examiner is approved and active.
        return "This slot is no longer available."
    if slot_has_started(slot):
        return "This slot has already started and can no longer be booked."
    existing = active_booking_for(exam.id)
    if existing is not None:
        if existing.slot_id == slot.id:
            return "You have already booked this slot."
        return "You already have a booking for this examination."
    if slot.available_seats() == 0:
        return "This slot is full."
    return None


def student_bookings_split():
    """The current student's bookings as (upcoming, history)."""
    bookings = (
        Booking.query.filter_by(student_id=current_user.id)
        .join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time, Booking.id)
        .all()
    )
    upcoming = [b for b in bookings if b.status == BOOKING_BOOKED and not slot_has_started(b.slot)]
    history = [b for b in reversed(bookings) if b not in upcoming]
    return upcoming, history


@main.get("/student/examinations")
@role_required(ROLE_STUDENT)
def student_examinations():
    exams = bookable_examinations()
    booked_exam_ids = {
        b.examination_id
        for b in Booking.query.filter(Booking.student_id == current_user.id, Booking.status != BOOKING_CANCELLED)
    }
    return render_template("student_examinations.html", exams=exams, booked_exam_ids=booked_exam_ids)


@main.get("/student/examinations/<int:exam_id>")
@role_required(ROLE_STUDENT)
def student_examination(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    if not is_bookable_examination(exam):
        abort(404)
    slots = (
        ExaminationSlot.query.join(User, ExaminationSlot.examiner_id == User.id)
        .filter(
            ExaminationSlot.examination_id == exam.id,
            ExaminationSlot.status == "open",
            # Hide slots of examiners who are not approved and active.
            User.is_active.is_(True),
            User.approval_status == "approved",
        )
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time)
        .all()
    )
    slots = [s for s in slots if not slot_has_started(s)]
    return render_template(
        "student_exam_slots.html", exam=exam, slots=slots, my_booking=active_booking_for(exam.id)
    )


@main.post("/student/slots/<int:slot_id>/book")
@role_required(ROLE_STUDENT)
def book_slot(slot_id):
    slot = db.get_or_404(ExaminationSlot, slot_id)
    exam = slot.examination
    if is_bookable_examination(exam):
        back = redirect(url_for("main.student_examination", exam_id=exam.id))
    else:
        back = redirect(url_for("main.student_examinations"))

    reason = booking_block_reason(slot)
    if reason:
        flash(reason, "warning")
        return back

    try:
        db.session.add(Booking(student_id=current_user.id, slot=slot))
        db.session.flush()
        # Count again inside the same transaction, after our own insert. SQLite
        # allows one writer at a time, so a booking committed by another request
        # is included here and the seat can never be oversold.
        if slot.active_booking_count() > slot.capacity:
            db.session.rollback()
            flash("This slot is full.", "warning")
            return back
        db.session.commit()
    except IntegrityError:
        # The partial unique index: one active booking per student per examination.
        db.session.rollback()
        flash("You already have a booking for this examination.", "warning")
        return back
    except OperationalError:
        db.session.rollback()
        flash("The portal is busy right now. Please try booking again.", "danger")
        return back
    except ValueError:
        db.session.rollback()
        flash("This booking could not be made.", "danger")
        return back

    flash(f"Booked {exam.name} on {slot.exam_date:%d %b %Y} at {slot.start_time:%H:%M}.", "success")
    return redirect(url_for("main.student_bookings"))


@main.get("/student/bookings")
@role_required(ROLE_STUDENT)
def student_bookings():
    upcoming, history = student_bookings_split()
    return render_template(
        "student_bookings.html",
        upcoming=upcoming,
        history=history,
        cancellable_ids=cancellable_booking_ids(upcoming),
    )


def cancellation_block_reason(booking):
    """Why this booking cannot be cancelled now, or None if it can."""
    if booking.status == BOOKING_CANCELLED:
        return "This booking is already cancelled."
    if booking.status != BOOKING_BOOKED:
        return "Completed bookings cannot be cancelled."
    if slot_has_started(booking.slot):
        return "This slot has already started, so the booking can no longer be cancelled."
    if booking_window_state(booking.slot.examination) != "open":
        return "Bookings can only be cancelled while the booking window is open."
    return None


def cancellable_booking_ids(bookings):
    """Used only to decide which Cancel buttons to show; the POST checks again."""
    return {b.id for b in bookings if cancellation_block_reason(b) is None}


@main.post("/student/bookings/<int:booking_id>/cancel")
@role_required(ROLE_STUDENT)
def cancel_booking(booking_id):
    # Filtering by student_id means another student's booking is simply "not found".
    booking = Booking.query.filter_by(id=booking_id, student_id=current_user.id).first_or_404()
    reason = cancellation_block_reason(booking)
    if reason:
        flash(reason, "warning")
        return redirect(url_for("main.student_bookings"))

    exam_name = booking.slot.examination.name
    booking.cancel()  # keeps the row, sets status and cancelled_at
    db.session.commit()
    flash(f"Your booking for {exam_name} has been cancelled. The seat is free again.", "success")
    return redirect(url_for("main.student_bookings"))


# Rubric criteria. Weightages are percentages of the examination total and must
# reach exactly 100% before results can be calculated; here we only stop them
# going over 100% so criteria can be added one at a time.

RUBRIC_LOCKED_MESSAGE = "The rubric is locked because this examination already has evaluations."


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


def save_criterion(form, exam, criterion):
    """Check name and weightage rules, then save. Returns True on success."""
    name = form.criterion_name.data
    duplicate = RubricCriterion.query.filter(
        RubricCriterion.examination_id == exam.id,
        func.lower(RubricCriterion.criterion_name) == name.lower(),
        RubricCriterion.id != criterion.id,
    ).first()
    if duplicate is not None:
        form.criterion_name.errors.append(f"This examination already has a criterion called {duplicate.criterion_name}.")
        return False

    # When editing, leave this criterion's old weightage out of the total.
    others = total_weightage(exam, exclude_id=criterion.id)
    if round(others + form.weightage.data, 2) > 100:
        form.weightage.errors.append(
            f"Total weightage would be {round(others + form.weightage.data, 2):g}%. "
            f"Only {round(100 - others, 2):g}% is left for this criterion."
        )
        return False

    criterion.examination_id = exam.id
    criterion.criterion_name = name
    criterion.maximum_marks = form.maximum_marks.data
    criterion.weightage = form.weightage.data
    criterion.description = (form.description.data or "").strip() or None
    try:
        db.session.add(criterion)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        form.criterion_name.errors.append("This examination already has a criterion with that name.")
        return False
    except ValueError as exc:
        db.session.rollback()
        flash(f"Could not save the criterion: {exc}", "danger")
        return False
    return True


@main.post("/admin/examinations/<int:exam_id>/criteria")
@role_required(ROLE_ADMIN)
def create_criterion(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    back = redirect(url_for("main.edit_examination", exam_id=exam.id))
    if rubric_locked(exam):
        flash(RUBRIC_LOCKED_MESSAGE, "warning")
        return back

    # Prefixed so its field ids do not clash with the examination form on the same page.
    form = CriterionForm(prefix="criterion")
    if form.validate_on_submit() and save_criterion(form, exam, RubricCriterion()):
        flash(f"Criterion {form.criterion_name.data} added.", "success")
        return back
    # Show the errors on a focused page rather than the long examination page.
    return render_template("criterion_form.html", form=form, exam=exam, criterion=None,
                           rubric_total=total_weightage(exam))


@main.route("/admin/criteria/<int:criterion_id>/edit", methods=["GET", "POST"])
@role_required(ROLE_ADMIN)
def edit_criterion(criterion_id):
    criterion = db.get_or_404(RubricCriterion, criterion_id)
    exam = criterion.examination
    back = redirect(url_for("main.edit_examination", exam_id=exam.id))
    if rubric_locked(exam):
        flash(RUBRIC_LOCKED_MESSAGE, "warning")
        return back

    form = CriterionForm(obj=criterion)
    if form.validate_on_submit() and save_criterion(form, exam, criterion):
        flash(f"Criterion {criterion.criterion_name} updated.", "success")
        return back
    return render_template("criterion_form.html", form=form, exam=exam, criterion=criterion,
                           rubric_total=total_weightage(exam))


@main.post("/admin/criteria/<int:criterion_id>/delete")
@role_required(ROLE_ADMIN)
def delete_criterion(criterion_id):
    criterion = db.get_or_404(RubricCriterion, criterion_id)
    exam = criterion.examination
    back = redirect(url_for("main.edit_examination", exam_id=exam.id))
    if rubric_locked(exam):
        flash(RUBRIC_LOCKED_MESSAGE, "warning")
        return back

    # No evaluations exist, so no scores can point at this criterion.
    name = criterion.criterion_name
    db.session.delete(criterion)
    db.session.commit()
    flash(f"Criterion {name} deleted.", "success")
    return back


# Examiner evaluation. Drafts may be partial and have no total; submitting
# needs every criterion, computes the weighted total on the server, marks the
# booking completed and locks the evaluation for the examiner.

LOCKED_EVALUATION_STATUSES = ("submitted", "published")


class EvaluationForm(FlaskForm):
    """Base form; build_evaluation_form() adds one score field per criterion."""

    remarks = TextAreaField("Remarks", validators=[Optional(), Length(max=2000)])
    save_draft = SubmitField("Save draft")
    submit_evaluation = SubmitField("Submit evaluation")


def finite_number(form, field):
    # float() accepts "nan" and "inf", which would slip past a range check.
    if field.data is not None and not math.isfinite(field.data):
        raise ValidationError("Enter a real number.")


def score_field_name(criterion):
    return f"score_{criterion.id}"


def build_evaluation_form(criteria, evaluation=None):
    """Create a form with one optional score box for each rubric criterion."""

    class Form(EvaluationForm):
        pass

    for criterion in criteria:
        field = FloatField(
            criterion.criterion_name,
            validators=[
                Optional(),
                finite_number,
                NumberRange(
                    min=0,
                    max=criterion.maximum_marks,
                    message=f"Enter marks from 0 to {criterion.maximum_marks:g}.",
                ),
            ],
        )
        setattr(Form, score_field_name(criterion), field)

    data = {}
    if evaluation is not None:
        data["remarks"] = evaluation.remarks
        for score in evaluation.scores:
            data[f"score_{score.rubric_criterion_id}"] = score.marks_awarded
    return Form(data=data)


def rubric_ready(exam):
    return len(exam.rubric_criteria) > 0 and total_weightage(exam) == 100


def weighted_total(exam, criteria, marks):
    """sum(marks / criterion max * weightage / 100 * exam max), rounded to 2 places."""
    total = sum(
        marks[c.id] / c.maximum_marks * c.weightage / 100 * exam.maximum_marks for c in criteria
    )
    return round(total, 2)


def own_booking_or_404(booking_id):
    """A non-cancelled booking in one of the current examiner's slots; 404 otherwise."""
    return (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .filter(
            Booking.id == booking_id,
            ExaminationSlot.examiner_id == current_user.id,
            Booking.status != BOOKING_CANCELLED,
        )
        .first_or_404()
    )


def evaluation_status_label(booking):
    if booking.evaluation is None:
        return "Not started"
    return booking.evaluation.status.capitalize()


def save_evaluation(form, booking, criteria, submit):
    """Save a draft or submit. Returns True on success."""
    marks = {c.id: form[score_field_name(c)].data for c in criteria}
    if submit:
        missing = [c for c in criteria if marks[c.id] is None]
        for c in missing:
            form[score_field_name(c)].errors.append("A score is required to submit.")
        if missing:
            return False

    exam = booking.slot.examination
    evaluation = booking.evaluation or Evaluation(booking=booking)
    existing = {score.rubric_criterion_id: score for score in evaluation.scores}
    for criterion in criteria:
        value, score = marks[criterion.id], existing.get(criterion.id)
        if value is None:
            if score is not None:
                # The examiner cleared this box on a draft, so drop that score.
                evaluation.scores.remove(score)
        elif score is not None:
            score.marks_awarded = value
        else:
            evaluation.scores.append(EvaluationScore(rubric_criterion=criterion, marks_awarded=value))

    evaluation.remarks = (form.remarks.data or "").strip() or None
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
        flash("This evaluation was changed by another request. Please reload and try again.", "danger")
        return False
    except ValueError as exc:
        db.session.rollback()
        flash(f"Could not save the evaluation: {exc}", "danger")
        return False
    return True


@main.get("/examiner/examinations/<int:exam_id>/students")
@role_required(ROLE_EXAMINER)
def examiner_students(exam_id):
    exam = assigned_examination_or_404(exam_id)
    bookings = (
        Booking.query.join(ExaminationSlot, Booking.slot_id == ExaminationSlot.id)
        .join(User, Booking.student_id == User.id)
        .filter(
            Booking.examination_id == exam.id,
            ExaminationSlot.examiner_id == current_user.id,
            Booking.status != BOOKING_CANCELLED,
        )
        .order_by(ExaminationSlot.exam_date, ExaminationSlot.start_time, User.name)
        .all()
    )
    rows = [
        {"booking": b, "started": slot_has_started(b.slot), "status": evaluation_status_label(b)}
        for b in bookings
    ]
    return render_template("examiner_students.html", exam=exam, rows=rows, rubric_ready=rubric_ready(exam))


@main.route("/examiner/bookings/<int:booking_id>/evaluate", methods=["GET", "POST"])
@role_required(ROLE_EXAMINER)
def evaluate_booking(booking_id):
    booking = own_booking_or_404(booking_id)
    exam = booking.slot.examination
    criteria = sorted(exam.rubric_criteria, key=lambda c: c.id)
    evaluation = booking.evaluation
    back = redirect(url_for("main.examiner_students", exam_id=exam.id))

    if evaluation is not None and evaluation.status in LOCKED_EVALUATION_STATUSES:
        if request.method == "POST":
            flash("This evaluation has been submitted and can no longer be edited.", "warning")
            return back
        scores = {score.rubric_criterion_id: score.marks_awarded for score in evaluation.scores}
        return render_template(
            "evaluation_form.html", booking=booking, exam=exam, criteria=criteria, form=None,
            evaluation=evaluation, scores=scores,
        )

    if not slot_has_started(booking.slot):
        flash("You can evaluate this student once their slot has started.", "warning")
        return back
    # An evaluation locks the rubric, so it must be complete before the first draft.
    if not rubric_ready(exam):
        flash("The rubric must have criteria totalling exactly 100% before evaluation can start.", "warning")
        return back

    form = build_evaluation_form(criteria, evaluation)
    if form.validate_on_submit():
        submit = bool(form.submit_evaluation.data)
        if save_evaluation(form, booking, criteria, submit):
            if submit:
                flash(f"Evaluation for {booking.student.name} submitted.", "success")
                return back
            flash("Draft saved.", "success")
            return redirect(url_for("main.evaluate_booking", booking_id=booking.id))
    return render_template(
        "evaluation_form.html", booking=booking, exam=exam, criteria=criteria, form=form,
        evaluation=evaluation, scores=None,
    )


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
    state = booking_window_state(exam)
    if state == "not_set":
        return "Results cannot be published because this examination has no booking window."
    if state != "closed":
        return f"Results can be published only after the booking window closes ({local_dt_filter(exam.booking_end)})."
    if not bookings:
        return "There are no bookings to publish results for."
    outstanding = sum(1 for b in bookings if needs_evaluation(b))
    if outstanding:
        return f"{outstanding} booking(s) still need a submitted evaluation."
    return None


@main.get("/admin/examinations/<int:exam_id>/results")
@role_required(ROLE_ADMIN)
def admin_exam_results(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    bookings = eligible_bookings(exam)
    statuses = [b.evaluation.status if b.evaluation else "not_started" for b in bookings]
    counts = {
        "eligible": len(bookings),
        "submitted": sum(1 for s in statuses if s in ("submitted", "published")),
        "draft": statuses.count("draft"),
        "not_started": statuses.count("not_started"),
        "cancelled": Booking.query.filter_by(examination_id=exam.id, status=BOOKING_CANCELLED).count(),
    }
    counts["outstanding"] = counts["eligible"] - counts["submitted"]
    return render_template(
        "admin_exam_results.html",
        exam=exam,
        bookings=bookings,
        counts=counts,
        block_reason=publication_block_reason(exam, bookings),
    )


@main.post("/admin/examinations/<int:exam_id>/publish")
@role_required(ROLE_ADMIN)
def publish_results(exam_id):
    exam = db.get_or_404(Examination, exam_id)
    back = redirect(url_for("main.admin_exam_results", exam_id=exam.id))
    # Recheck everything here; the button being visible proves nothing.
    bookings = eligible_bookings(exam)
    reason = publication_block_reason(exam, bookings)
    if reason:
        flash(reason, "warning")
        return back

    published_at = utcnow()
    try:
        for booking in bookings:
            booking.evaluation.status = "published"
            booking.evaluation.published_at = published_at
        exam.results_published = True
        db.session.commit()  # all evaluations and the flag change together, or not at all
    except (IntegrityError, OperationalError, ValueError):
        db.session.rollback()
        flash("Results could not be published, so nothing was changed. Please try again.", "danger")
        return back

    flash(f"Results published for {len(bookings)} student(s).", "success")
    return back


# Student results. A result is visible only to its own student, and only when
# both the evaluation and its examination are published.


def published_results_query():
    """The current student's published evaluations; every result page starts here."""
    return (
        Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
        .join(Examination, Booking.examination_id == Examination.id)
        .filter(
            Booking.student_id == current_user.id,
            Evaluation.status == "published",
            Examination.results_published.is_(True),
        )
    )


@main.get("/student/results")
@role_required(ROLE_STUDENT)
def student_results():
    results = published_results_query().order_by(Evaluation.published_at.desc(), Evaluation.id.desc()).all()
    return render_template("student_results.html", results=results)


@main.get("/student/results/<int:evaluation_id>")
@role_required(ROLE_STUDENT)
def student_result_detail(evaluation_id):
    # Someone else's, unpublished and unknown results all look the same: 404.
    evaluation = published_results_query().filter(Evaluation.id == evaluation_id).first_or_404()
    scores = sorted(evaluation.scores, key=lambda s: s.rubric_criterion_id)
    return render_template("student_result_detail.html", evaluation=evaluation, scores=scores)
