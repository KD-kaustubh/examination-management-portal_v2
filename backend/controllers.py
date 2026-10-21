from functools import wraps
from urllib.parse import urlsplit

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from sqlalchemy.exc import IntegrityError
from wtforms import PasswordField, SelectField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, EqualTo, Length, Optional, Regexp

from backend.models import COURSE_STATUSES, ROLE_ADMIN, ROLE_EXAMINER, ROLE_STUDENT, Course, User, db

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
    return render_template("admin_dashboard.html", pending_count=pending_count, course_count=course_count)


@main.get("/admin/examiners")
@role_required(ROLE_ADMIN)
def admin_examiners():
    examiners = User.query.filter_by(role=ROLE_EXAMINER).order_by(User.created_at, User.id).all()
    pending = [e for e in examiners if e.approval_status == "pending"]
    reviewed = [e for e in examiners if e.approval_status != "pending"]
    return render_template("admin_examiners.html", pending=pending, reviewed=reviewed)


def set_examiner_status(user_id, status):
    """Approve or reject one examiner; any other account is refused."""
    user = db.session.get(User, user_id)
    if user is None or user.role != ROLE_EXAMINER:
        flash("Examiner not found.", "danger")
    elif user.approval_status == status:
        flash(f"{user.name} is already {status}.", "info")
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
    return render_template("examiner_dashboard.html")


@main.get("/student/dashboard")
@role_required(ROLE_STUDENT)
def student_dashboard():
    return render_template("student_dashboard.html")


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
