"""Admin examination management."""

from datetime import datetime
from urllib.parse import quote

import pytest
from helpers import csrf_token, login

from backend.models import Course, Examination, db

PAGE = "/admin/examinations"
NEW = "/admin/examinations/new"


@pytest.fixture
def courses(app):
    """One active and one archived course; returns their ids."""
    with app.app_context():
        active = Course(code="MAD1", name="Modern Application Development I")
        archived = Course(code="OLD1", name="Retired Course", status="archived")
        db.session.add_all([active, archived])
        db.session.commit()
        return {"active": active.id, "archived": archived.id}


@pytest.fixture
def make_exam(app, courses):
    def _make(course_key="active", **fields):
        values = {"name": "Viva 1", "exam_type": "Viva", "duration_minutes": 30, "maximum_marks": 50}
        values.update(fields)
        with app.app_context():
            exam = Examination(course_id=courses[course_key], **values)
            db.session.add(exam)
            db.session.commit()
            return exam.id

    return _make


def exam_data(client, course_id, path=NEW, **fields):
    data = {
        "course_id": str(course_id),
        "name": "Viva 1",
        "exam_type": "Viva",
        "duration_minutes": "30",
        "maximum_marks": "50",
        "slot_creation_start": "",
        "slot_creation_end": "",
        "booking_start": "",
        "booking_end": "",
        "status": "draft",
        "csrf_token": csrf_token(client, path),
    }
    data.update(fields)
    return data


WINDOWS = {
    "slot_creation_start": "2026-11-01T09:00",
    "slot_creation_end": "2026-11-05T17:00",
    "booking_start": "2026-11-06T09:00",
    "booking_end": "2026-11-10T17:00",
}


def all_exams(app):
    with app.app_context():
        return Examination.query.all()


def get_exam(app, exam_id):
    with app.app_context():
        exam = db.session.get(Examination, exam_id)
        _ = exam.course  # load before the context closes
        return exam


# Listing


def test_admin_can_list_examinations(admin_client, make_exam):
    make_exam(name="Viva 1")
    make_exam(name="Final Practical", exam_type="Practical")

    html = admin_client.get(PAGE).get_data(as_text=True)

    assert "Examinations (2)" in html
    assert "Viva 1" in html and "Final Practical" in html and "MAD1" in html
    assert "Draft" in html


def test_dashboard_links_to_examinations(admin_client, make_exam):
    make_exam()

    html = admin_client.get("/admin/dashboard").get_data(as_text=True)

    assert f'href="{PAGE}"' in html
    assert "1 examination set up" in html


# Creating


def test_admin_can_create_draft_examination(app, admin_client, courses):
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["active"], name="  Viva 1  "))

    assert response.status_code == 302
    assert response.headers["Location"] == PAGE
    [exam] = all_exams(app)
    exam = get_exam(app, exam.id)
    assert exam.course.code == "MAD1"
    assert (exam.name, exam.exam_type, exam.duration_minutes, exam.maximum_marks) == ("Viva 1", "Viva", 30, 50)
    assert exam.status == "draft"
    assert exam.slot_creation_start is None and exam.booking_end is None
    assert exam.results_published is False
    assert "Examination Viva 1 created." in admin_client.get(PAGE).get_data(as_text=True)


def test_windows_are_stored_in_utc_and_shown_in_local_time(app, admin_client, courses):
    admin_client.post(NEW, data=exam_data(admin_client, courses["active"], status="booking_open", **WINDOWS))

    [exam] = all_exams(app)
    # TestConfig inherits the default IST offset (+05:30).
    assert exam.slot_creation_start == datetime(2026, 11, 1, 3, 30)
    assert exam.booking_end == datetime(2026, 11, 10, 11, 30)
    assert exam.status == "booking_open"

    html = admin_client.get(PAGE).get_data(as_text=True)
    assert "01 Nov 2026, 09:00" in html
    edit_html = admin_client.get(f"{PAGE}/{exam.id}/edit").get_data(as_text=True)
    assert 'value="2026-11-01T09:00"' in edit_html


def test_new_form_only_offers_active_courses(admin_client, courses):
    html = admin_client.get(NEW).get_data(as_text=True)

    assert "MAD1" in html
    assert "OLD1" not in html


def test_archived_course_cannot_be_used_for_new_examination(app, admin_client, courses):
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["archived"]))

    assert response.status_code == 200
    assert "Not a valid choice." in response.get_data(as_text=True)
    assert all_exams(app) == []


def test_nonexistent_course_is_rejected(app, admin_client, courses):
    response = admin_client.post(NEW, data=exam_data(admin_client, 99999))

    assert response.status_code == 200
    assert all_exams(app) == []


def test_new_form_warns_when_no_active_courses(admin_client):
    html = admin_client.get(NEW).get_data(as_text=True)

    assert "There are no active courses." in html


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"name": ""}, "This field is required."),
        ({"exam_type": ""}, "This field is required."),
        ({"name": "x" * 201}, "Field cannot be longer than 200 characters."),
        ({"duration_minutes": "0"}, "Number must be at least 1."),
        ({"duration_minutes": "-5"}, "Number must be at least 1."),
        ({"duration_minutes": "abc"}, "Not a valid integer value."),
        ({"maximum_marks": "0"}, "Maximum marks must be greater than 0."),
        ({"maximum_marks": ""}, "This field is required."),
        ({"duration_minutes": ""}, "This field is required."),
        ({"maximum_marks": "-10"}, "Maximum marks must be greater than 0."),
        ({"maximum_marks": "lots"}, "Not a valid float value."),
        ({"status": "cancelled"}, "Not a valid choice."),
        ({"slot_creation_start": "next tuesday", "slot_creation_end": "2026-11-05T17:00"}, "Not a valid datetime value."),
    ],
)
def test_invalid_fields_are_rejected(app, admin_client, courses, fields, message):
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["active"], **fields))

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert all_exams(app) == []


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"slot_creation_start": "2026-11-01T09:00"}, "Slot creation window needs both an opening and a closing time."),
        ({"booking_end": "2026-11-10T17:00"}, "Booking window needs both an opening and a closing time."),
        (
            {"slot_creation_start": "2026-11-05T17:00", "slot_creation_end": "2026-11-01T09:00"},
            "Slot creation must close after it opens.",
        ),
        (
            {"booking_start": "2026-11-06T09:00", "booking_end": "2026-11-06T09:00"},
            "Booking must close after it opens.",
        ),
        (
            dict(WINDOWS, booking_start="2026-11-04T09:00"),
            "Booking cannot open before slot creation closes.",
        ),
    ],
)
def test_invalid_windows_are_rejected(app, admin_client, courses, fields, message):
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["active"], **fields))

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert all_exams(app) == []


@pytest.mark.parametrize(
    "status, fields, message",
    [
        ("slot_creation", {}, "Set the slot creation window before using this status."),
        (
            "booking_open",
            {"slot_creation_start": WINDOWS["slot_creation_start"], "slot_creation_end": WINDOWS["slot_creation_end"]},
            "Set both windows before using this status.",
        ),
        ("closed", {}, "Set both windows before using this status."),
        ("completed", {}, "Set both windows before using this status."),
    ],
)
def test_status_requires_matching_windows(app, admin_client, courses, status, fields, message):
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["active"], status=status, **fields))

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert all_exams(app) == []


def test_slot_creation_status_needs_only_slot_window(app, admin_client, courses):
    fields = {k: v for k, v in WINDOWS.items() if k.startswith("slot")}
    response = admin_client.post(NEW, data=exam_data(admin_client, courses["active"], status="slot_creation", **fields))

    assert response.status_code == 302
    assert all_exams(app)[0].status == "slot_creation"


# Editing


def test_admin_can_edit_examination(app, admin_client, courses, make_exam):
    exam_id = make_exam()
    path = f"{PAGE}/{exam_id}/edit"
    assert 'value="Viva 1"' in admin_client.get(path).get_data(as_text=True)

    response = admin_client.post(
        path,
        data=exam_data(
            admin_client, courses["active"], path,
            name="Viva 1 (revised)", exam_type="Oral", duration_minutes="45", maximum_marks="40.5",
            status="slot_creation", slot_creation_start=WINDOWS["slot_creation_start"],
            slot_creation_end=WINDOWS["slot_creation_end"],
        ),
    )

    assert response.status_code == 302
    exam = get_exam(app, exam_id)
    assert (exam.name, exam.exam_type, exam.duration_minutes, exam.maximum_marks) == (
        "Viva 1 (revised)", "Oral", 45, 40.5,
    )
    assert exam.status == "slot_creation"
    assert len(all_exams(app)) == 1


def test_edit_can_move_examination_to_another_active_course(app, admin_client, courses, make_exam):
    with app.app_context():
        other = Course(code="DBMS", name="Database Systems")
        db.session.add(other)
        db.session.commit()
        other_id = other.id
    exam_id = make_exam()
    path = f"{PAGE}/{exam_id}/edit"

    admin_client.post(path, data=exam_data(admin_client, other_id, path))

    assert get_exam(app, exam_id).course.code == "DBMS"


def test_examination_of_archived_course_can_still_be_edited(app, admin_client, make_exam, courses):
    exam_id = make_exam(course_key="archived")
    path = f"{PAGE}/{exam_id}/edit"
    assert "OLD1" in admin_client.get(path).get_data(as_text=True)

    response = admin_client.post(path, data=exam_data(admin_client, courses["archived"], path, name="Renamed"))

    assert response.status_code == 302
    assert get_exam(app, exam_id).name == "Renamed"


def test_edit_cannot_move_examination_to_archived_course(app, admin_client, courses, make_exam):
    exam_id = make_exam()
    path = f"{PAGE}/{exam_id}/edit"

    response = admin_client.post(path, data=exam_data(admin_client, courses["archived"], path))

    assert response.status_code == 200
    assert get_exam(app, exam_id).course.code == "MAD1"


@pytest.mark.parametrize(
    "fields",
    [{"status": "finished"}, {"maximum_marks": "-1"}, {"booking_start": "2026-11-06T09:00"}],
)
def test_invalid_edit_leaves_examination_unchanged(app, admin_client, courses, make_exam, fields):
    exam_id = make_exam()
    path = f"{PAGE}/{exam_id}/edit"

    response = admin_client.post(path, data=exam_data(admin_client, courses["active"], path, name="Changed", **fields))

    assert response.status_code == 200
    exam = get_exam(app, exam_id)
    assert (exam.name, exam.status, exam.maximum_marks) == ("Viva 1", "draft", 50)


def test_clearing_windows_on_edit_stores_none(app, admin_client, courses, make_exam):
    exam_id = make_exam(slot_creation_start=datetime(2026, 11, 1), slot_creation_end=datetime(2026, 11, 2))
    path = f"{PAGE}/{exam_id}/edit"

    admin_client.post(path, data=exam_data(admin_client, courses["active"], path))

    exam = get_exam(app, exam_id)
    assert exam.slot_creation_start is None and exam.slot_creation_end is None


@pytest.mark.parametrize("method", ["get", "post"])
def test_nonexistent_examination_returns_404(admin_client, courses, method):
    path = f"{PAGE}/99999/edit"
    data = exam_data(admin_client, courses["active"]) if method == "post" else None

    assert getattr(admin_client, method)(path, data=data).status_code == 404


# Access control


@pytest.mark.parametrize("path", [PAGE, NEW, f"{PAGE}/1/edit"])
def test_logged_out_users_are_redirected_to_login(client, make_exam, path):
    make_exam()

    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


@pytest.mark.parametrize("role", ["student", "examiner"])
@pytest.mark.parametrize("path", [PAGE, NEW, f"{PAGE}/1/edit"])
def test_non_admins_cannot_access_examination_routes(app, client, users, courses, make_exam, role, path):
    make_exam()
    login(client, users[role])

    assert client.get(path).status_code == 403
    if path != PAGE:  # the list page is GET-only
        data = exam_data(client, courses["active"], f"/{role}/dashboard", name="Hacked")
        assert client.post(path, data=data).status_code == 403

    exams = all_exams(app)
    assert [e.name for e in exams] == ["Viva 1"]


def test_logged_out_post_does_not_create_examination(app, client, courses):
    client.post(NEW, data=exam_data(client, courses["active"], "/login"))

    assert all_exams(app) == []


# Method and CSRF protection


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_create_requires_valid_csrf_token(app, admin_client, courses, token):
    data = exam_data(admin_client, courses["active"])
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert admin_client.post(NEW, data=data).status_code == 400
    assert all_exams(app) == []


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_edit_requires_valid_csrf_token(app, admin_client, courses, make_exam, token):
    exam_id = make_exam()
    path = f"{PAGE}/{exam_id}/edit"
    data = exam_data(admin_client, courses["active"], path, name="Changed")
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert admin_client.post(path, data=data).status_code == 400
    assert get_exam(app, exam_id).name == "Viva 1"


def test_get_requests_do_not_change_examinations(app, admin_client, courses, make_exam):
    exam_id = make_exam()

    admin_client.get(f"{NEW}?course_id={courses['active']}&name=Sneaky&exam_type=x&duration_minutes=5&maximum_marks=5")
    admin_client.get(f"{PAGE}/{exam_id}/edit?name=Sneaky&status=completed")

    exams = all_exams(app)
    assert len(exams) == 1
    assert (exams[0].name, exams[0].status) == ("Viva 1", "draft")


def test_examination_list_is_read_only(admin_client, courses):
    assert admin_client.post(PAGE, data=exam_data(admin_client, courses["active"])).status_code == 405
