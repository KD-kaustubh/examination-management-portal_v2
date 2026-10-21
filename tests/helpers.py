"""Shared helpers for tests that drive the app through HTTP requests."""

import re
from urllib.parse import quote

from backend.models import User

PASSWORD = "secret-pass"
CSRF_RE = re.compile(r'name="csrf_token"[^>]*value="([^"]+)"')


def csrf_token(client, path="/login"):
    """Read the real CSRF token from a rendered page, as a browser would."""
    html = client.get(path).get_data(as_text=True)
    return CSRF_RE.search(html).group(1)


def login(client, email, password=PASSWORD, next_url=None):
    path = "/login" if next_url is None else f"/login?next={quote(next_url, safe='')}"
    return client.post(path, data={"email": email, "password": password, "csrf_token": csrf_token(client)})


def find_user(app, email):
    with app.app_context():
        return User.query.filter_by(email=email).first()
