"""Authentication and role-based access tests.

CSRF protection stays enabled here, exactly as in production: each POST first
GETs a page and submits the real token from the rendered form.

Users are created in short app contexts rather than with the `db` fixture,
because a request reuses an already-pushed app context, which would let
Flask-Login's cached user leak between requests.
"""

import re
from urllib.parse import quote

import pytest

from backend.controllers import is_safe_next_url
from backend.models import User, db

PASSWORD = "secret-pass"
CSRF_RE = re.compile(r'name="csrf_token"[^>]*value="([^"]+)"')


def csrf_token(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    return CSRF_RE.search(html).group(1)


def register(client, **fields):
    data = {
        "name": "New User",
        "email": "new@example.com",
        "role": "student",
        "department": "",
        "phone": "",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
        "csrf_token": csrf_token(client, "/register"),
    }
    data.update(fields)
    return client.post("/register", data=data)


def login(client, email, password=PASSWORD, next_url=None):
    path = "/login" if next_url is None else f"/login?next={quote(next_url, safe='')}"
    return client.post(path, data={"email": email, "password": password, "csrf_token": csrf_token(client)})


def find_user(app, email):
    with app.app_context():
        return User.query.filter_by(email=email).first()


@pytest.fixture
def create_user(app):
    def _create(email, role="student", **fields):
        with app.app_context():
            user = User(name=fields.pop("name", "Test User"), email=email, password=PASSWORD, role=role, **fields)
            db.session.add(user)
            db.session.commit()
            return user.id

    return _create


@pytest.fixture
def users(create_user):
    create_user("admin@example.com", role="admin")
    create_user("examiner@example.com", role="examiner", approval_status="approved")
    create_user("student@example.com", role="student")
    return {
        "admin": "admin@example.com",
        "examiner": "examiner@example.com",
        "student": "student@example.com",
    }


# Registration


def test_student_registration_succeeds_with_hashed_password(app, client):
    response = register(client, email="Stu@Example.com", department="CSE", phone="+91 98765 43210")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    user = find_user(app, "stu@example.com")
    assert user.role == "student"
    assert user.approval_status is None
    assert user.department == "CSE"
    assert user.phone == "+91 98765 43210"
    assert PASSWORD not in user.password_hash
    assert user.check_password(PASSWORD)


def test_examiner_registration_stays_pending(app, client):
    response = register(client, email="exam@example.com", role="examiner")

    assert response.status_code == 302
    assert find_user(app, "exam@example.com").approval_status == "pending"
    page = client.get("/login").get_data(as_text=True)
    assert "once the Admin approves your account" in page


def test_registration_cannot_create_admin(app, client):
    response = register(client, email="sneaky@example.com", role="admin")

    assert response.status_code == 200
    assert "Not a valid choice" in response.get_data(as_text=True)
    assert find_user(app, "sneaky@example.com") is None


def test_registration_ignores_approval_and_activation_fields(app, client):
    register(client, email="exam@example.com", role="examiner", approval_status="approved", is_active="0")

    user = find_user(app, "exam@example.com")
    assert user.approval_status == "pending"
    assert user.is_active is True


@pytest.mark.parametrize("email", ["taken@example.com", "TAKEN@Example.COM"])
def test_duplicate_email_shows_form_error(app, client, create_user, email):
    create_user("taken@example.com")

    response = register(client, email=email)

    assert response.status_code == 200
    assert "An account with this email already exists." in response.get_data(as_text=True)
    with app.app_context():
        assert User.query.count() == 1


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"name": ""}, "This field is required."),
        ({"email": "not-an-email"}, "Enter a valid email address."),
        ({"password": "short", "confirm_password": "short"}, "Field must be between 8 and 128 characters long."),
        ({"confirm_password": "different-pass"}, "Passwords must match."),
        ({"phone": "call me"}, "Use 7-20 digits"),
    ],
)
def test_invalid_registration_fields_are_rejected(app, client, fields, message):
    response = register(client, **fields)

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    with app.app_context():
        assert User.query.count() == 0


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_registration_requires_valid_csrf_token(app, client, token):
    data = {
        "name": "No Token",
        "email": "notoken@example.com",
        "role": "student",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
    }
    if token:
        data["csrf_token"] = token

    response = client.post("/register", data=data)

    assert response.status_code == 400
    assert find_user(app, "notoken@example.com") is None


def test_registration_does_not_log_user_in(client):
    register(client)

    response = client.get("/student/dashboard")
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")


# Login and logout


def test_student_can_log_in(client, users):
    response = login(client, "Student@Example.com")

    assert response.status_code == 302
    assert response.headers["Location"] == "/student/dashboard"
    assert client.get("/student/dashboard").status_code == 200


def test_seeded_admin_can_log_in_after_init_db(app, client, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "head@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "seeded-admin-pw")
    result = app.test_cli_runner().invoke(args=["init-db"])
    assert result.exit_code == 0

    response = login(client, "head@example.com", password="seeded-admin-pw")

    assert response.headers["Location"] == "/admin/dashboard"
    assert client.get("/admin/dashboard").status_code == 200


@pytest.mark.parametrize(
    "email, password",
    [("student@example.com", "wrong-password"), ("nobody@example.com", PASSWORD)],
)
def test_bad_credentials_give_generic_error(client, users, email, password):
    response = login(client, email, password=password)

    assert response.status_code == 200
    assert "Invalid email or password." in response.get_data(as_text=True)
    assert client.get("/student/dashboard").status_code == 302


def test_inactive_user_cannot_log_in(client, create_user):
    create_user("off@example.com", is_active=False)

    response = login(client, "off@example.com")

    assert response.status_code == 200
    assert "deactivated" in response.get_data(as_text=True)
    assert client.get("/student/dashboard").status_code == 302


@pytest.mark.parametrize(
    "status, message",
    [("pending", "awaiting Admin approval"), ("rejected", "registration was rejected")],
)
def test_unapproved_examiner_cannot_log_in(client, create_user, status, message):
    create_user("exam@example.com", role="examiner", approval_status=status)

    response = login(client, "exam@example.com")

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert client.get("/examiner/dashboard").status_code == 302


def test_approved_examiner_can_log_in(client, users):
    response = login(client, users["examiner"])

    assert response.headers["Location"] == "/examiner/dashboard"
    assert client.get("/examiner/dashboard").status_code == 200


def test_logout_requires_post_and_csrf(client, users):
    login(client, users["student"])

    assert client.get("/logout").status_code == 405
    assert client.post("/logout").status_code == 400
    assert client.get("/student/dashboard").status_code == 200

    token = csrf_token(client, "/student/dashboard")
    response = client.post("/logout", data={"csrf_token": token})

    assert response.status_code == 302
    assert client.get("/student/dashboard").status_code == 302


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_login_requires_valid_csrf_token(client, users, token):
    data = {"email": users["student"], "password": PASSWORD}
    if token:
        data["csrf_token"] = token

    assert client.post("/login", data=data).status_code == 400
    assert client.get("/student/dashboard").status_code == 302


def test_deactivated_user_loses_existing_session(app, client, users):
    login(client, users["student"])
    with app.app_context():
        User.query.filter_by(email=users["student"]).one().is_active = False
        db.session.commit()

    response = client.get("/student/dashboard")

    # Flask-Login treats inactive users as logged out, so this is a login redirect.
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")


def test_examiner_loses_access_when_approval_revoked(app, client, users):
    login(client, users["examiner"])
    with app.app_context():
        User.query.filter_by(email=users["examiner"]).one().approval_status = "pending"
        db.session.commit()

    response = client.get("/examiner/dashboard")

    assert response.status_code == 302
    assert response.headers["Location"] == "/login"
    assert "awaiting Admin approval" in client.get("/login").get_data(as_text=True)


# Authorization


@pytest.mark.parametrize("role", ["admin", "examiner", "student"])
def test_each_role_reaches_own_dashboard(client, users, role):
    login(client, users[role])

    response = client.get(f"/{role}/dashboard")

    assert response.status_code == 200
    assert f"{role.capitalize()} dashboard" in response.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/admin/dashboard", "/examiner/dashboard", "/student/dashboard"])
def test_logged_out_user_is_redirected_to_login(client, path):
    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


@pytest.mark.parametrize(
    "role, path",
    [
        ("student", "/admin/dashboard"),
        ("student", "/examiner/dashboard"),
        ("examiner", "/admin/dashboard"),
        ("examiner", "/student/dashboard"),
        ("admin", "/student/dashboard"),
        ("admin", "/examiner/dashboard"),
    ],
)
def test_users_cannot_open_other_role_dashboards(client, users, role, path):
    login(client, users[role])

    assert client.get(path).status_code == 403


def test_admin_cannot_use_registration_to_create_admin(app, client, users):
    login(client, users["admin"])

    assert client.get("/register").status_code == 302
    response = client.post(
        "/register",
        data={
            "name": "Second Admin",
            "email": "second@example.com",
            "role": "admin",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "csrf_token": csrf_token(client, "/admin/dashboard"),
        },
    )

    assert response.status_code == 302
    with app.app_context():
        assert User.query.filter_by(role="admin").count() == 1


def test_safe_next_url_is_followed(client, users):
    response = login(client, users["student"], next_url="/student/dashboard?tab=1")

    assert response.headers["Location"] == "/student/dashboard?tab=1"


@pytest.mark.parametrize(
    "next_url",
    [
        "https://evil.example.com/",
        "//evil.example.com",
        "/\\evil.example.com",
        "/\t/evil.example.com",
        "javascript:alert(1)",
        "evil.example.com",
    ],
)
def test_unsafe_next_url_falls_back_to_dashboard(client, users, next_url):
    response = login(client, users["student"], next_url=next_url)

    assert response.headers["Location"] == "/student/dashboard"


@pytest.mark.parametrize(
    "target, safe",
    [
        ("/student/dashboard", True),
        ("/admin/dashboard?x=1", True),
        (None, False),
        ("", False),
        ("https://evil.example.com", False),
        ("//evil.example.com", False),
        ("/\\evil.example.com", False),
        ("/\n/evil.example.com", False),
    ],
)
def test_is_safe_next_url(target, safe):
    assert is_safe_next_url(target) is safe


def test_health_still_works_when_logged_in(client, users):
    login(client, users["student"])

    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}
