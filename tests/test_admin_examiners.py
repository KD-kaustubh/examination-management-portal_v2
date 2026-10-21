"""Admin approval and rejection of examiner accounts."""

from urllib.parse import quote

import pytest
from helpers import csrf_token, find_user, login

from backend.models import User

PAGE = "/admin/examiners"


def set_status(client, user_id, action, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, PAGE)
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"{PAGE}/{user_id}/{action}", data=data)


@pytest.fixture
def pending_id(create_user):
    return create_user("pending@example.com", role="examiner", name="Pat Pending", department="Physics")


@pytest.fixture
def admin_client(client, users):
    login(client, users["admin"])
    return client


def status_of(app, email):
    return find_user(app, email).approval_status


# Viewing the page


def test_admin_sees_pending_and_reviewed_examiners(admin_client, pending_id):
    html = admin_client.get(PAGE).get_data(as_text=True)

    assert "Pending approval (1)" in html
    assert "Pat Pending" in html and "pending@example.com" in html and "Physics" in html
    assert "Reviewed (1)" in html  # the approved examiner from the `users` fixture
    assert "password" not in html.lower()
    assert "scrypt" not in html


def test_dashboard_shows_pending_count_and_link(admin_client, pending_id):
    html = admin_client.get("/admin/dashboard").get_data(as_text=True)

    assert "1 pending" in html
    assert f'href="{PAGE}"' in html


def test_logged_out_user_is_redirected_to_login(client):
    response = client.get(PAGE)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(PAGE, safe='')}"


@pytest.mark.parametrize("role", ["student", "examiner"])
def test_non_admins_cannot_open_page_or_change_status(app, client, users, pending_id, role):
    login(client, users[role])

    assert client.get(PAGE).status_code == 403
    token = csrf_token(client, f"/{role}/dashboard")
    response = client.post(f"{PAGE}/{pending_id}/approve", data={"csrf_token": token})

    assert response.status_code == 403
    assert status_of(app, "pending@example.com") == "pending"


def test_logged_out_post_does_not_change_status(app, client, pending_id):
    response = client.post(f"{PAGE}/{pending_id}/approve", data={"csrf_token": csrf_token(client)})

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")
    assert status_of(app, "pending@example.com") == "pending"


# Approving and rejecting


def test_admin_can_approve_pending_examiner(app, admin_client, pending_id):
    response = set_status(admin_client, pending_id, "approve")

    assert response.status_code == 302
    assert response.headers["Location"] == PAGE
    assert status_of(app, "pending@example.com") == "approved"
    assert "Pat Pending has been approved." in admin_client.get(PAGE).get_data(as_text=True)


def test_admin_can_reject_pending_examiner_without_deleting(app, admin_client, pending_id):
    set_status(admin_client, pending_id, "reject")

    user = find_user(app, "pending@example.com")
    assert user is not None
    assert user.approval_status == "rejected"
    assert user.is_active is True


def test_approved_examiner_can_log_in(app, admin_client, pending_id):
    set_status(admin_client, pending_id, "approve")
    admin_client.post("/logout", data={"csrf_token": csrf_token(admin_client, PAGE)})

    response = login(admin_client, "pending@example.com")

    assert response.headers["Location"] == "/examiner/dashboard"
    assert admin_client.get("/examiner/dashboard").status_code == 200


def test_rejected_examiner_cannot_log_in(app, admin_client, pending_id):
    set_status(admin_client, pending_id, "reject")
    admin_client.post("/logout", data={"csrf_token": csrf_token(admin_client, PAGE)})

    response = login(admin_client, "pending@example.com")

    assert "registration was rejected" in response.get_data(as_text=True)
    assert admin_client.get("/examiner/dashboard").status_code == 302


def test_admin_can_reverse_a_decision(app, admin_client, pending_id):
    set_status(admin_client, pending_id, "approve")
    set_status(admin_client, pending_id, "reject")

    assert status_of(app, "pending@example.com") == "rejected"


@pytest.mark.parametrize("action, status", [("approve", "approved"), ("reject", "rejected")])
def test_repeating_an_action_is_safe(app, admin_client, pending_id, action, status):
    set_status(admin_client, pending_id, action)
    response = set_status(admin_client, pending_id, action)

    assert response.status_code == 302
    assert status_of(app, "pending@example.com") == status
    assert f"Pat Pending is already {status}." in admin_client.get(PAGE).get_data(as_text=True)


# Refusing other accounts


@pytest.mark.parametrize("action", ["approve", "reject"])
@pytest.mark.parametrize("email", ["student@example.com", "admin@example.com"])
def test_students_and_admins_cannot_be_changed(app, admin_client, users, action, email):
    user_id = find_user(app, email).id

    response = set_status(admin_client, user_id, action)

    assert response.status_code == 302
    assert find_user(app, email).approval_status is None
    assert "Examiner not found." in admin_client.get(PAGE).get_data(as_text=True)


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_nonexistent_user_is_handled_safely(app, admin_client, action):
    response = set_status(admin_client, 99999, action)

    assert response.status_code == 302
    assert "Examiner not found." in admin_client.get(PAGE).get_data(as_text=True)


# Method and CSRF protection


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_get_request_does_not_change_status(app, admin_client, pending_id, action):
    response = admin_client.get(f"{PAGE}/{pending_id}/{action}")

    assert response.status_code == 405
    assert status_of(app, "pending@example.com") == "pending"


@pytest.mark.parametrize("token", [None, "invalid-token"])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_post_without_valid_csrf_token_is_rejected(app, admin_client, pending_id, action, token):
    response = set_status(admin_client, pending_id, action, token=token)

    assert response.status_code == 400
    assert status_of(app, "pending@example.com") == "pending"


def test_submitted_role_or_status_fields_are_ignored(app, admin_client, pending_id):
    token = csrf_token(admin_client, PAGE)
    admin_client.post(
        f"{PAGE}/{pending_id}/reject",
        data={"csrf_token": token, "approval_status": "approved", "role": "admin"},
    )

    user = find_user(app, "pending@example.com")
    assert user.approval_status == "rejected"
    assert user.role == "examiner"
    with app.app_context():
        assert User.query.filter_by(role="admin").count() == 1
