"""Shared helpers for tests that drive the JSON API."""

from datetime import timedelta

from backend.models import User, utcnow

PASSWORD = "secret-pass"


def login(client, email, password=PASSWORD):
    """Log in and return the Authorization header for later requests."""
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.get_json()
    return {"Authorization": f"Bearer {response.get_json()['access_token']}"}


def find_user(app, email):
    with app.app_context():
        return User.query.filter_by(email=email).first()


def hours_from_now(hours):
    """A naive UTC datetime, as stored in the database."""
    return utcnow().replace(second=0, microsecond=0) + timedelta(hours=hours)


def local_iso(dt, offset_minutes=330):
    """A UTC datetime as the local "YYYY-MM-DDTHH:MM" string the API uses."""
    return (dt + timedelta(minutes=offset_minutes)).strftime("%Y-%m-%dT%H:%M")
