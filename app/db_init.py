"""Database creation and initial Admin seeding.

Run with ``flask --app run init-db`` or call ``init_db()`` inside an app context.
Safe to run repeatedly: tables are only created if missing and an existing
Admin is never modified.
"""

import os

from app.extensions import db
# Importing models registers every table on db.metadata before create_all().
from app.models import ROLE_ADMIN, User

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
