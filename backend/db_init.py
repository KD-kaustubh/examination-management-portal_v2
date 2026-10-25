"""Table creation and initial Admin seeding (``flask init-db``).

Safe to rerun: only missing tables are created and an existing Admin is
never modified.
"""

import logging
import os

import click
from flask.cli import with_appcontext

# Importing models registers every table on db.metadata before create_all().
from backend.models import ROLE_ADMIN, User, db

log = logging.getLogger(__name__)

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


def ensure_admin():
    """Create the Admin from .env when none exists yet (called on every app start).

    Does nothing when an Admin already exists or the credentials are not set.
    """
    if User.query.filter_by(role=ROLE_ADMIN).first() is not None:
        return None
    try:
        admin, _ = init_db()
    except InitializationError as exc:
        log.warning("No Admin account yet: %s", exc)
        return None
    log.info("Created the Admin account %s.", admin.email)
    return admin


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


# Runs a scheduled job immediately (`flask run-job`).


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
