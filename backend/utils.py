"""Small helpers shared by the API, services and background jobs.

Datetimes in the database are naive UTC. The API exchanges examination
windows as local wall-clock strings ("YYYY-MM-DDTHH:MM", the format of an
HTML datetime-local input), and slot dates/times are local values already.
"""

import math
import re
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import func, literal_column
from sqlalchemy.exc import IntegrityError

from backend.models import User, db, utcnow

DATETIME_FORMAT = "%Y-%m-%dT%H:%M"
DATE_FORMAT = "%Y-%m-%d"
TIME_FORMAT = "%H:%M"
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class ApiError(Exception):
    def __init__(self, message, status=400, errors=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.errors = errors or {}


def not_found(what="Record"):
    return ApiError(f"{what} not found.", 404)


# Time zone conversion (a fixed offset from config).


def _offset():
    return timedelta(minutes=current_app.config["TIMEZONE_OFFSET_MINUTES"])


def local_to_utc(value):
    return value - _offset() if value is not None else None


def utc_to_local(value):
    return value + _offset() if value is not None else None


def now_local():
    return utc_to_local(utcnow())


def local_midnight_utc(day):
    """The UTC moment a local calendar day starts."""
    return local_to_utc(datetime.combine(day, datetime.min.time()))


def local_date_sql(column):
    """"YYYY-MM-DD" of a UTC column, shifted to the local calendar day."""
    offset = current_app.config["TIMEZONE_OFFSET_MINUTES"]
    if db.engine.dialect.name == "postgresql":
        # Literals, not bound parameters: Postgres must see the same expression in SELECT and GROUP BY.
        return func.to_char(column + literal_column(f"interval '{offset:d} minutes'"), literal_column("'YYYY-MM-DD'"))
    return func.date(column, f"{offset:+d} minutes")


def iso_local(value):
    return utc_to_local(value).strftime(DATETIME_FORMAT) if value is not None else None


def display_local(value):
    if value is None:
        return "—"
    return utc_to_local(value).strftime("%d %b %Y, %H:%M")


def iso_date(value):
    return value.strftime(DATE_FORMAT) if value is not None else None


def iso_time(value):
    return value.strftime(TIME_FORMAT) if value is not None else None


class Payload:
    """Reads and validates a JSON request body, collecting errors per field."""

    def __init__(self, data):
        self.data = data if isinstance(data, dict) else {}
        self.errors = {}

    def has(self, name):
        return name in self.data

    def error(self, name, message):
        self.errors.setdefault(name, message)

    def _raw(self, name):
        value = self.data.get(name)
        if isinstance(value, str):
            value = value.strip()
            if value == "":
                return None
        return value

    def text(self, name, required=False, max_len=None, min_len=None, pattern=None, message=None):
        value = self._raw(name)
        if value is None:
            if required:
                self.error(name, "This field is required.")
            return None
        if not isinstance(value, str):
            value = str(value)
        if max_len is not None and len(value) > max_len:
            self.error(name, f"Use at most {max_len} characters.")
        elif min_len is not None and len(value) < min_len:
            self.error(name, f"Use at least {min_len} characters.")
        elif pattern is not None and not re.match(pattern, value):
            self.error(name, message or "Enter a valid value.")
        return value

    def email(self, name, required=True):
        value = self.text(name, required=required, max_len=255, pattern=EMAIL_PATTERN,
                          message="Enter a valid email address.")
        return value.lower() if value else value

    def number(self, name, required=False, integer=False, min_value=None, max_value=None, positive=False):
        value = self._raw(name)
        if value is None:
            if required:
                self.error(name, "This field is required.")
            return None
        if isinstance(value, bool):
            self.error(name, "Enter a number.")
            return None
        try:
            number = int(value) if integer else float(value)
        except (TypeError, ValueError):
            self.error(name, "Enter a whole number." if integer else "Enter a number.")
            return None
        if integer and isinstance(value, float) and not value.is_integer():
            self.error(name, "Enter a whole number.")
            return None
        # float() accepts "nan" and "inf", which would slip past a range check.
        if not math.isfinite(number):
            self.error(name, "Enter a real number.")
            return None
        if positive and number <= 0:
            self.error(name, "Must be greater than 0.")
        elif min_value is not None and number < min_value:
            self.error(name, f"Must be at least {min_value:g}.")
        elif max_value is not None and number > max_value:
            self.error(name, f"Must be at most {max_value:g}.")
        return number

    def phone(self, name="phone"):
        """Optional; exactly 10 digits once spaces and dashes are removed."""
        value = self._raw(name)
        if value is None:
            return None
        digits = re.sub(r"[\s-]", "", str(value))
        if not re.fullmatch(r"\d{10}", digits):
            self.error(name, "Enter a 10-digit phone number.")
            return None
        return digits

    def choice(self, name, choices, required=False, default=None):
        value = self._raw(name)
        if value is None:
            if required and default is None:
                self.error(name, "This field is required.")
            return default
        if value not in choices:
            self.error(name, "Choose one of: " + ", ".join(choices) + ".")
            return default
        return value

    def boolean(self, name, default=False):
        value = self.data.get(name, default)
        return bool(value) if not isinstance(value, str) else value.lower() in ("1", "true", "yes", "on")

    def _parse(self, name, fmt, kind, required):
        value = self._raw(name)
        if value is None:
            if required:
                self.error(name, "This field is required.")
            return None
        try:
            parsed = datetime.strptime(str(value)[: len(datetime(2000, 1, 1).strftime(fmt))], fmt)
        except ValueError:
            self.error(name, f"Enter a valid {kind}.")
            return None
        return parsed

    def local_datetime(self, name, required=False):
        """A local datetime-local value, returned as naive UTC."""
        parsed = self._parse(name, DATETIME_FORMAT, "date and time", required)
        return local_to_utc(parsed) if parsed is not None else None

    def date(self, name, required=False):
        parsed = self._parse(name, DATE_FORMAT, "date", required)
        return parsed.date() if parsed is not None else None

    def time(self, name, required=False):
        parsed = self._parse(name, TIME_FORMAT, "time", required)
        return parsed.time() if parsed is not None else None

    def raise_if_errors(self, message="Please correct the highlighted fields."):
        if self.errors:
            raise ApiError(message, 400, self.errors)


def phone_taken(phone, exclude_user_id=None):
    if not phone:
        return False
    query = User.query.filter(User.phone == phone)
    if exclude_user_id is not None:
        query = query.filter(User.id != exclude_user_id)
    return query.first() is not None


def commit_or_error(message):
    """Commit, turning database rule violations into a 409 ApiError."""
    try:
        db.session.commit()
    except ValueError as exc:  # our own validate_integrity() messages, written for users
        db.session.rollback()
        raise ApiError(f"{message}: {exc}", 409)
    except IntegrityError:  # the raw text contains the SQL statement, so it is not shown
        db.session.rollback()
        raise ApiError(f"{message}: it conflicts with existing data.", 409)


def field_error(name, message, status=400):
    return ApiError(message, status, {name: message})


# Ids are 32-bit integer columns in Postgres; a larger number can never match a row.
MAX_ID = 2**31 - 1


def id_arg(args, name):
    """A numeric id from the query string, or None when absent.

    Anything that is not a sensible id (letters, or larger than an id column
    holds) becomes 0, which matches nothing; the database would reject it.
    """
    value = (args.get(name) or "").strip()
    if not value:
        return None
    return int(value) if value.isdigit() and int(value) <= MAX_ID else 0


def query_text(args, name="q"):
    value = (args.get(name) or "").strip()
    return value or None


def like(value):
    """A LIKE pattern for a case-insensitive "contains" search."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
