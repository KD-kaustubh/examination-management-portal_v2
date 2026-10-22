"""Admin assigning and unassigning examiners to examinations."""

from datetime import date, time
from urllib.parse import quote

import pytest
from helpers import csrf_token, login

from backend.models import Course, Examination, ExaminationSlot, ExaminerAssignment, User, db


@pytest.fixture
def exam_id(app):
    with app.app_context():
        exam = Examination(
            course=Course(code="MAD1", name="Modern Application Development I"),
            name="Viva 1",
            exam_type="Viva",
            duration_minutes=30,
            maximum_marks=50,
        )
        db.session.add(exam)
        db.session.commit()
        return exam.id


@pytest.fixture
def examiner_id(app, users):
    """The approved examiner from the `users` fixture."""
    with app.app_context():
        return User.query.filter_by(email=users["examiner"]).one().id


def edit_page(exam_id):
    return f"/admin/examinations/{exam_id}/edit"


def assign(client, exam_id, examiner_id, token="from-page"):
    data = {"examiner_id": str(examiner_id)}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, edit_page(exam_id))
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/admin/examinations/{exam_id}/examiners", data=data)


def unassign(client, exam_id, examiner_id, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, edit_page(exam_id))
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/admin/examinations/{exam_id}/examiners/{examiner_id}/remove", data=data)


def assigned_ids(app, exam_id):
    with app.app_context():
        return sorted(a.examiner_id for a in ExaminerAssignment.query.filter_by(examination_id=exam_id))


def add_slot(app, exam_id, examiner_id, status="open"):
    with app.app_context():
        slot = ExaminationSlot(
            examination_id=exam_id,
            examiner_id=examiner_id,
            exam_date=date(2030, 1, 10),
            start_time=time(10, 0),
            end_time=time(10, 30),
            capacity=2,
            status=status,
        )
        db.session.add(slot)
        db.session.commit()


# Assigning


def test_admin_can_assign_approved_examiner(app, admin_client, exam_id, examiner_id):
    response = assign(admin_client, exam_id, examiner_id)

    assert response.status_code == 302
    assert response.headers["Location"] == edit_page(exam_id)
    assert assigned_ids(app, exam_id) == [examiner_id]
    html = admin_client.get(edit_page(exam_id)).get_data(as_text=True)
    assert "Test User assigned to Viva 1." in html
    assert "Assigned examiners (1)" in html


def test_edit_page_lists_only_unassigned_eligible_examiners(app, admin_client, exam_id, examiner_id, create_user):
    create_user("pending@example.com", role="examiner", name="Pending Person")
    create_user("off@example.com", role="examiner", name="Inactive Person", approval_status="approved", is_active=False)

    html = admin_client.get(edit_page(exam_id)).get_data(as_text=True)
    assert f'<option value="{examiner_id}">' in html
    assert "Pending Person" not in html and "Inactive Person" not in html

    assign(admin_client, exam_id, examiner_id)
    html = admin_client.get(edit_page(exam_id)).get_data(as_text=True)
    assert f'<option value="{examiner_id}">' not in html
    assert "No other approved examiners are available to assign." in html


def test_duplicate_assignment_shows_friendly_message(app, admin_client, exam_id, examiner_id):
    assign(admin_client, exam_id, examiner_id)

    response = assign(admin_client, exam_id, examiner_id)

    assert response.status_code == 302
    assert assigned_ids(app, exam_id) == [examiner_id]
    assert "is already assigned to this examination." in admin_client.get(edit_page(exam_id)).get_data(as_text=True)


@pytest.mark.parametrize(
    "email, fields",
    [
        ("pending@example.com", {"role": "examiner"}),
        ("rejected@example.com", {"role": "examiner", "approval_status": "rejected"}),
        ("inactive@example.com", {"role": "examiner", "approval_status": "approved", "is_active": False}),
        ("stu@example.com", {"role": "student"}),
        ("boss@example.com", {"role": "admin"}),
    ],
)
def test_ineligible_users_cannot_be_assigned(app, admin_client, exam_id, create_user, email, fields):
    user_id = create_user(email, **fields)

    response = assign(admin_client, exam_id, user_id)

    assert response.status_code == 302
    assert assigned_ids(app, exam_id) == []
    assert "Choose an approved, active examiner." in admin_client.get(edit_page(exam_id)).get_data(as_text=True)


@pytest.mark.parametrize("value", ["99999", "", "abc"])
def test_invalid_examiner_id_is_handled_safely(app, admin_client, exam_id, users, value):
    response = admin_client.post(
        f"/admin/examinations/{exam_id}/examiners",
        data={"examiner_id": value, "csrf_token": csrf_token(admin_client, edit_page(exam_id))},
    )

    assert response.status_code == 302
    assert assigned_ids(app, exam_id) == []


def test_nonexistent_examination_returns_404(admin_client, examiner_id):
    assert assign(admin_client, 99999, examiner_id, token=csrf_token(admin_client, "/admin/dashboard")).status_code == 404
    token = csrf_token(admin_client, "/admin/dashboard")
    assert unassign(admin_client, 99999, examiner_id, token=token).status_code == 404


# Unassigning


def test_admin_can_unassign_examiner_without_slots(app, admin_client, exam_id, examiner_id):
    assign(admin_client, exam_id, examiner_id)

    response = unassign(admin_client, exam_id, examiner_id)

    assert response.status_code == 302
    assert assigned_ids(app, exam_id) == []
    with app.app_context():
        assert db.session.get(User, examiner_id) is not None
    assert "Test User unassigned from Viva 1." in admin_client.get(edit_page(exam_id)).get_data(as_text=True)


@pytest.mark.parametrize("slot_status", ["open", "cancelled"])
def test_examiner_with_slots_cannot_be_unassigned(app, admin_client, exam_id, examiner_id, slot_status):
    assign(admin_client, exam_id, examiner_id)
    add_slot(app, exam_id, examiner_id, status=slot_status)

    response = unassign(admin_client, exam_id, examiner_id)

    assert response.status_code == 302
    assert assigned_ids(app, exam_id) == [examiner_id]
    with app.app_context():
        assert ExaminationSlot.query.count() == 1
    html = admin_client.get(edit_page(exam_id)).get_data(as_text=True)
    assert "cannot be unassigned" in html
    assert "Has slots" in html


def test_unassigning_someone_not_assigned_is_safe(app, admin_client, exam_id, examiner_id):
    for user_id in (examiner_id, 99999):
        response = unassign(admin_client, exam_id, user_id)
        assert response.status_code == 302
    assert "is not assigned to this examination." in admin_client.get(edit_page(exam_id)).get_data(as_text=True)


# Access, method and CSRF protection


@pytest.mark.parametrize("action", ["assign", "remove"])
def test_logged_out_users_are_redirected(app, client, exam_id, examiner_id, action):
    path = f"/admin/examinations/{exam_id}/examiners" + (f"/{examiner_id}/remove" if action == "remove" else "")
    data = {"examiner_id": str(examiner_id), "csrf_token": csrf_token(client)}

    response = client.post(path, data=data)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"
    assert assigned_ids(app, exam_id) == []


@pytest.mark.parametrize("role", ["student", "examiner"])
def test_non_admins_cannot_change_assignments(app, client, users, exam_id, examiner_id, role):
    with app.app_context():
        db.session.add(ExaminerAssignment(examination_id=exam_id, examiner_id=examiner_id))
        db.session.commit()
    login(client, users[role])
    token = csrf_token(client, f"/{role}/dashboard")

    assert client.post(f"/admin/examinations/{exam_id}/examiners",
                       data={"examiner_id": str(examiner_id), "csrf_token": token}).status_code == 403
    assert unassign(client, exam_id, examiner_id, token=token).status_code == 403
    assert assigned_ids(app, exam_id) == [examiner_id]


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_assignment_requires_valid_csrf_token(app, admin_client, exam_id, examiner_id, token):
    assert assign(admin_client, exam_id, examiner_id, token=token).status_code == 400
    assert assigned_ids(app, exam_id) == []


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_unassignment_requires_valid_csrf_token(app, admin_client, exam_id, examiner_id, token):
    assign(admin_client, exam_id, examiner_id)

    assert unassign(admin_client, exam_id, examiner_id, token=token).status_code == 400
    assert assigned_ids(app, exam_id) == [examiner_id]


def test_get_requests_cannot_change_assignments(app, admin_client, exam_id, examiner_id):
    assert admin_client.get(f"/admin/examinations/{exam_id}/examiners?examiner_id={examiner_id}").status_code == 405
    assign(admin_client, exam_id, examiner_id)
    assert admin_client.get(f"/admin/examinations/{exam_id}/examiners/{examiner_id}/remove").status_code == 405
    assert assigned_ids(app, exam_id) == [examiner_id]
