"""Admin course management."""

from urllib.parse import quote

import pytest
from helpers import csrf_token, login

from backend.models import Course, db

PAGE = "/admin/courses"
NEW = "/admin/courses/new"


def course_data(client, path=NEW, **fields):
    data = {
        "code": "MAD1",
        "name": "Modern Application Development I",
        "description": "Flask and SQLite.",
        "status": "active",
        "csrf_token": csrf_token(client, path),
    }
    data.update(fields)
    return data


def get_course(app, code):
    with app.app_context():
        return Course.query.filter_by(code=code).first()


def course_count(app):
    with app.app_context():
        return Course.query.count()


@pytest.fixture
def make_course(app):
    def _make(code="MAD1", name="Modern Application Development I", **fields):
        with app.app_context():
            course = Course(code=code, name=name, **fields)
            db.session.add(course)
            db.session.commit()
            return course.id

    return _make


# Listing


def test_admin_can_list_courses(admin_client, make_course):
    make_course("MAD1", "Modern Application Development I")
    make_course("DBMS", "Database Systems", status="archived")

    html = admin_client.get(PAGE).get_data(as_text=True)

    assert "Courses (2)" in html
    assert "MAD1" in html and "Database Systems" in html
    assert "Archived" in html


def test_dashboard_links_to_course_management(admin_client, make_course):
    make_course()

    html = admin_client.get("/admin/dashboard").get_data(as_text=True)

    assert f'href="{PAGE}"' in html
    assert "1 course in the portal" in html


# Creating


def test_admin_can_create_course(app, admin_client):
    response = admin_client.post(NEW, data=course_data(admin_client, code=" mad1 "))

    assert response.status_code == 302
    assert response.headers["Location"] == PAGE
    course = get_course(app, "MAD1")
    assert course.name == "Modern Application Development I"
    assert course.description == "Flask and SQLite."
    assert course.status == "active"
    assert "Course MAD1 created." in admin_client.get(PAGE).get_data(as_text=True)


def test_blank_description_is_stored_as_none(app, admin_client):
    admin_client.post(NEW, data=course_data(admin_client, description="   "))

    assert get_course(app, "MAD1").description is None


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"code": ""}, "This field is required."),
        ({"name": ""}, "This field is required."),
        ({"code": "MAD 1"}, "Use letters, digits, - or _ only."),
        ({"code": "X" * 21}, "Field cannot be longer than 20 characters."),
        ({"status": "deleted"}, "Not a valid choice."),
    ],
)
def test_invalid_course_fields_are_rejected(app, admin_client, fields, message):
    response = admin_client.post(NEW, data=course_data(admin_client, **fields))

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert course_count(app) == 0


@pytest.mark.parametrize("code", ["MAD1", "mad1"])
def test_duplicate_course_code_is_rejected_on_create(app, admin_client, make_course, code):
    make_course("MAD1")

    response = admin_client.post(NEW, data=course_data(admin_client, code=code, name="Another"))

    assert response.status_code == 200
    assert "Course code MAD1 is already in use." in response.get_data(as_text=True)
    assert course_count(app) == 1


# Editing


def test_admin_can_edit_course(app, admin_client, make_course):
    course_id = make_course("MAD1")
    path = f"{PAGE}/{course_id}/edit"
    assert 'value="MAD1"' in admin_client.get(path).get_data(as_text=True)

    response = admin_client.post(
        path,
        data=course_data(admin_client, path, code="MAD2", name="Renamed", description="", status="archived"),
    )

    assert response.status_code == 302
    assert get_course(app, "MAD1") is None
    course = get_course(app, "MAD2")
    assert course.id == course_id
    assert (course.name, course.description, course.status) == ("Renamed", None, "archived")


def test_saving_course_with_its_own_code_is_allowed(app, admin_client, make_course):
    course_id = make_course("MAD1")
    path = f"{PAGE}/{course_id}/edit"

    response = admin_client.post(path, data=course_data(admin_client, path, name="Same code"))

    assert response.status_code == 302
    assert get_course(app, "MAD1").name == "Same code"


def test_editing_to_existing_code_is_rejected(app, admin_client, make_course):
    make_course("MAD1")
    other_id = make_course("DBMS", "Database Systems")
    path = f"{PAGE}/{other_id}/edit"

    response = admin_client.post(path, data=course_data(admin_client, path, code="mad1", name="Clash"))

    assert response.status_code == 200
    assert "Course code MAD1 is already in use." in response.get_data(as_text=True)
    assert get_course(app, "DBMS").name == "Database Systems"


def test_invalid_edit_leaves_course_unchanged(app, admin_client, make_course):
    course_id = make_course("MAD1")
    path = f"{PAGE}/{course_id}/edit"

    response = admin_client.post(path, data=course_data(admin_client, path, name=""))

    assert response.status_code == 200
    assert get_course(app, "MAD1").name == "Modern Application Development I"


@pytest.mark.parametrize("method", ["get", "post"])
def test_nonexistent_course_returns_404(admin_client, method):
    path = f"{PAGE}/99999/edit"
    data = course_data(admin_client) if method == "post" else None

    response = getattr(admin_client, method)(path, data=data)

    assert response.status_code == 404


# Access control


ROUTES = [PAGE, NEW, f"{PAGE}/1/edit"]


@pytest.mark.parametrize("path", ROUTES)
def test_logged_out_users_are_redirected_to_login(client, make_course, path):
    make_course()

    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


@pytest.mark.parametrize("role", ["student", "examiner"])
@pytest.mark.parametrize("path", ROUTES)
def test_non_admins_cannot_access_course_routes(app, client, users, make_course, role, path):
    make_course()
    login(client, users[role])

    assert client.get(path).status_code == 403
    if path != PAGE:  # the list page is GET-only
        data = course_data(client, f"/{role}/dashboard", code="HACK")
        assert client.post(path, data=data).status_code == 403
    assert get_course(app, "HACK") is None
    assert get_course(app, "MAD1").name == "Modern Application Development I"


def test_logged_out_post_does_not_create_course(app, client):
    client.post(NEW, data={"code": "HACK", "name": "x", "status": "active", "csrf_token": csrf_token(client)})

    assert course_count(app) == 0


# Method and CSRF protection


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_create_requires_valid_csrf_token(app, admin_client, token):
    data = course_data(admin_client)
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert admin_client.post(NEW, data=data).status_code == 400
    assert course_count(app) == 0


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_edit_requires_valid_csrf_token(app, admin_client, make_course, token):
    course_id = make_course("MAD1")
    path = f"{PAGE}/{course_id}/edit"
    data = course_data(admin_client, path, name="Changed")
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert admin_client.post(path, data=data).status_code == 400
    assert get_course(app, "MAD1").name == "Modern Application Development I"


def test_get_requests_do_not_change_courses(app, admin_client, make_course):
    course_id = make_course("MAD1")

    admin_client.get(f"{NEW}?code=GETX&name=Sneaky&status=active")
    admin_client.get(f"{PAGE}/{course_id}/edit?name=Sneaky&status=archived")

    assert course_count(app) == 1
    course = get_course(app, "MAD1")
    assert (course.name, course.status) == ("Modern Application Development I", "active")


def test_course_list_is_read_only(admin_client):
    assert admin_client.post(PAGE, data=course_data(admin_client)).status_code == 405
