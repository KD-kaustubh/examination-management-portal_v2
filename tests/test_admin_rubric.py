"""Admin rubric (criteria) management."""

from datetime import date, time
from urllib.parse import quote

import pytest
from helpers import csrf_token, login

from backend.models import (
    Booking,
    Course,
    Evaluation,
    EvaluationScore,
    Examination,
    ExaminationSlot,
    RubricCriterion,
    User,
    db,
)


@pytest.fixture
def exams(app):
    """Two examinations of one course; returns their ids."""
    with app.app_context():
        course = Course(code="MAD1", name="Modern Application Development I")
        first = Examination(course=course, name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50)
        second = Examination(course=course, name="Viva 2", exam_type="Viva", duration_minutes=30, maximum_marks=50)
        db.session.add_all([first, second])
        db.session.commit()
        return {"first": first.id, "second": second.id}


def edit_page(exam_id):
    return f"/admin/examinations/{exam_id}/edit"


def add_criterion(client, exam_id, token="from-page", **fields):
    data = {
        "criterion-criterion_name": "Clarity",
        "criterion-maximum_marks": "10",
        "criterion-weightage": "40",
        "criterion-description": "",
    }
    data.update({f"criterion-{key}": value for key, value in fields.items()})
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, edit_page(exam_id))
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/admin/examinations/{exam_id}/criteria", data=data)


def make_criterion(app, exam_id, name="Clarity", maximum_marks=10, weightage=40):
    with app.app_context():
        criterion = RubricCriterion(
            examination_id=exam_id, criterion_name=name, maximum_marks=maximum_marks, weightage=weightage
        )
        db.session.add(criterion)
        db.session.commit()
        return criterion.id


def edit_data(client, criterion_id, token="from-page", **fields):
    data = {"criterion_name": "Clarity", "maximum_marks": "10", "weightage": "40", "description": ""}
    data.update(fields)
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, f"/admin/criteria/{criterion_id}/edit")
    elif token is not None:
        data["csrf_token"] = token
    return data


def delete(client, criterion_id, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, "/admin/dashboard")
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/admin/criteria/{criterion_id}/delete", data=data)


def criteria_of(app, exam_id):
    with app.app_context():
        return RubricCriterion.query.filter_by(examination_id=exam_id).order_by(RubricCriterion.id).all()


def get_criterion(app, criterion_id):
    with app.app_context():
        return db.session.get(RubricCriterion, criterion_id)


def add_evaluation(app, exam_id, users, criterion_id=None):
    """Create a booking with a draft evaluation (optionally scored) for the exam."""
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        student = User.query.filter_by(email=users["student"]).one()
        slot = ExaminationSlot(
            examination_id=exam_id, examiner=examiner, exam_date=date(2030, 1, 15),
            start_time=time(10, 0), end_time=time(10, 30), capacity=2,
        )
        booking = Booking(student=student, slot=slot)
        evaluation = Evaluation(booking=booking)
        db.session.add_all([slot, booking, evaluation])
        db.session.flush()
        if criterion_id is not None:
            db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion_id=criterion_id, marks_awarded=5))
        db.session.commit()
        return evaluation.id


# Viewing


def test_edit_page_shows_rubric_and_total(app, admin_client, exams):
    make_criterion(app, exams["first"], "Clarity", 10, 40)
    make_criterion(app, exams["first"], "Depth", 20, 35)

    html = admin_client.get(edit_page(exams["first"])).get_data(as_text=True)

    assert "Rubric (2)" in html
    assert "Clarity" in html and "Depth" in html
    assert "Total weightage 75% (25% left)" in html
    assert 'id="criterion-maximum_marks"' in html  # prefixed, no clash with the exam form


def test_edit_page_shows_complete_rubric(app, admin_client, exams):
    make_criterion(app, exams["first"], "Clarity", 10, 60)
    make_criterion(app, exams["first"], "Depth", 20, 40)

    html = admin_client.get(edit_page(exams["first"])).get_data(as_text=True)

    assert "Total weightage 100%" in html
    assert "Add criterion" not in html


# Creating


def test_admin_can_add_criterion(app, admin_client, exams):
    response = add_criterion(
        admin_client, exams["first"], criterion_name="  Clarity  ", maximum_marks="12.5", weightage="40",
        description="Explains clearly.",
    )

    assert response.status_code == 302
    assert response.headers["Location"] == edit_page(exams["first"])
    [criterion] = criteria_of(app, exams["first"])
    assert (criterion.criterion_name, criterion.maximum_marks, criterion.weightage) == ("Clarity", 12.5, 40)
    assert criterion.description == "Explains clearly."
    assert criteria_of(app, exams["second"]) == []
    assert "Criterion Clarity added." in admin_client.get(edit_page(exams["first"])).get_data(as_text=True)


def test_criteria_can_be_added_incrementally_up_to_100(app, admin_client, exams):
    for name, weight in [("A", "33.33"), ("B", "33.33"), ("C", "33.34")]:
        assert add_criterion(admin_client, exams["first"], criterion_name=name, weightage=weight).status_code == 302

    assert len(criteria_of(app, exams["first"])) == 3
    assert "Total weightage 100%" in admin_client.get(edit_page(exams["first"])).get_data(as_text=True)


def test_total_weightage_over_100_is_rejected(app, admin_client, exams):
    make_criterion(app, exams["first"], "Clarity", 10, 70)

    response = add_criterion(admin_client, exams["first"], criterion_name="Depth", weightage="31")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Total weightage would be 101%. Only 30% is left for this criterion." in html
    assert len(criteria_of(app, exams["first"])) == 1


def test_other_examinations_do_not_count_towards_total(app, admin_client, exams):
    make_criterion(app, exams["second"], "Clarity", 10, 90)

    assert add_criterion(admin_client, exams["first"], weightage="90").status_code == 302


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"criterion_name": ""}, "This field is required."),
        ({"criterion_name": "x" * 201}, "Field cannot be longer than 200 characters."),
        ({"maximum_marks": ""}, "This field is required."),
        ({"maximum_marks": "0"}, "Maximum marks must be greater than 0."),
        ({"maximum_marks": "-5"}, "Maximum marks must be greater than 0."),
        ({"maximum_marks": "ten"}, "Not a valid float value."),
        ({"weightage": ""}, "This field is required."),
        ({"weightage": "0"}, "Weightage must be greater than 0 and at most 100."),
        ({"weightage": "100.5"}, "Weightage must be greater than 0 and at most 100."),
        ({"weightage": "-1"}, "Weightage must be greater than 0 and at most 100."),
        ({"description": "x" * 2001}, "Field cannot be longer than 2000 characters."),
    ],
)
def test_invalid_criterion_fields_are_rejected(app, admin_client, exams, fields, message):
    response = add_criterion(admin_client, exams["first"], **fields)

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert criteria_of(app, exams["first"]) == []


@pytest.mark.parametrize("name", ["Clarity", "clarity", "  CLARITY "])
def test_duplicate_name_in_same_examination_is_rejected(app, admin_client, exams, name):
    make_criterion(app, exams["first"], "Clarity", 10, 20)

    response = add_criterion(admin_client, exams["first"], criterion_name=name, weightage="20")

    assert response.status_code == 200
    assert "This examination already has a criterion called Clarity." in response.get_data(as_text=True)
    assert len(criteria_of(app, exams["first"])) == 1


def test_same_name_allowed_in_different_examinations(app, admin_client, exams):
    make_criterion(app, exams["second"], "Clarity", 10, 20)

    assert add_criterion(admin_client, exams["first"], criterion_name="Clarity").status_code == 302


def test_nonexistent_examination_returns_404(admin_client):
    token = csrf_token(admin_client, "/admin/dashboard")
    assert add_criterion(admin_client, 99999, token=token).status_code == 404


# Editing


def test_admin_can_edit_criterion(app, admin_client, exams):
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 40)
    path = f"/admin/criteria/{criterion_id}/edit"
    assert 'value="Clarity"' in admin_client.get(path).get_data(as_text=True)

    response = admin_client.post(
        path, data=edit_data(admin_client, criterion_id, criterion_name="Clear speech", maximum_marks="15",
                             weightage="50", description="New text")
    )

    assert response.status_code == 302
    assert response.headers["Location"] == edit_page(exams["first"])
    criterion = get_criterion(app, criterion_id)
    assert (criterion.criterion_name, criterion.maximum_marks, criterion.weightage, criterion.description) == (
        "Clear speech", 15, 50, "New text",
    )


def test_edit_does_not_double_count_own_weightage(app, admin_client, exams):
    make_criterion(app, exams["first"], "Depth", 10, 40)
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 60)
    path = f"/admin/criteria/{criterion_id}/edit"

    # 40 + 60 is exactly 100; counting the old 60 again would wrongly reject this.
    response = admin_client.post(path, data=edit_data(admin_client, criterion_id, weightage="60"))
    assert response.status_code == 302

    response = admin_client.post(path, data=edit_data(admin_client, criterion_id, weightage="61"))
    assert response.status_code == 200
    assert "Only 60% is left for this criterion." in response.get_data(as_text=True)
    assert get_criterion(app, criterion_id).weightage == 60


def test_edit_keeping_own_name_is_allowed_but_not_another_name(app, admin_client, exams):
    make_criterion(app, exams["first"], "Depth", 10, 20)
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 20)
    path = f"/admin/criteria/{criterion_id}/edit"

    assert admin_client.post(path, data=edit_data(admin_client, criterion_id, weightage="25")).status_code == 302

    response = admin_client.post(path, data=edit_data(admin_client, criterion_id, criterion_name="depth"))
    assert response.status_code == 200
    assert "already has a criterion called Depth" in response.get_data(as_text=True)
    assert get_criterion(app, criterion_id).criterion_name == "Clarity"


def test_invalid_edit_leaves_criterion_unchanged(app, admin_client, exams):
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 40)
    path = f"/admin/criteria/{criterion_id}/edit"

    response = admin_client.post(path, data=edit_data(admin_client, criterion_id, maximum_marks="0", weightage="10"))

    assert response.status_code == 200
    criterion = get_criterion(app, criterion_id)
    assert (criterion.maximum_marks, criterion.weightage) == (10, 40)


@pytest.mark.parametrize("method", ["get", "post"])
def test_nonexistent_criterion_edit_returns_404(admin_client, method):
    data = {"csrf_token": csrf_token(admin_client, "/admin/dashboard")} if method == "post" else None
    assert getattr(admin_client, method)("/admin/criteria/99999/edit", data=data).status_code == 404


# Deleting


def test_admin_can_delete_criterion(app, admin_client, exams):
    keep_id = make_criterion(app, exams["first"], "Depth", 10, 30)
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 40)

    response = delete(admin_client, criterion_id)

    assert response.status_code == 302
    assert response.headers["Location"] == edit_page(exams["first"])
    assert [c.id for c in criteria_of(app, exams["first"])] == [keep_id]
    assert "Criterion Clarity deleted." in admin_client.get(edit_page(exams["first"])).get_data(as_text=True)


def test_nonexistent_criterion_delete_returns_404(admin_client):
    assert delete(admin_client, 99999).status_code == 404


# Locking once evaluations exist


def test_all_mutations_blocked_once_a_draft_evaluation_exists(app, admin_client, exams, users):
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 40)
    add_evaluation(app, exams["first"], users)
    path = f"/admin/criteria/{criterion_id}/edit"

    add_response = add_criterion(admin_client, exams["first"], criterion_name="Depth", weightage="20")
    # The locked edit page redirects, so take the token from the examination page.
    token = csrf_token(admin_client, edit_page(exams["first"]))
    edit_response = admin_client.post(path, data=edit_data(admin_client, criterion_id, token=token, weightage="10"))
    get_response = admin_client.get(path)
    delete_response = delete(admin_client, criterion_id)

    for response in (add_response, edit_response, get_response, delete_response):
        assert response.status_code == 302
        assert response.headers["Location"] == edit_page(exams["first"])
    [criterion] = criteria_of(app, exams["first"])
    assert (criterion.criterion_name, criterion.weightage) == ("Clarity", 40)
    html = admin_client.get(edit_page(exams["first"])).get_data(as_text=True)
    assert "The rubric is locked because this examination already has evaluations." in html
    assert "Add criterion" not in html


def test_lock_never_deletes_evaluations_or_scores(app, admin_client, exams, users):
    criterion_id = make_criterion(app, exams["first"], "Clarity", 10, 40)
    evaluation_id = add_evaluation(app, exams["first"], users, criterion_id=criterion_id)

    delete(admin_client, criterion_id)

    with app.app_context():
        assert db.session.get(Evaluation, evaluation_id) is not None
        assert EvaluationScore.query.count() == 1
        assert db.session.get(RubricCriterion, criterion_id) is not None


def test_evaluation_on_another_exam_does_not_lock(app, admin_client, exams, users):
    add_evaluation(app, exams["second"], users)

    assert add_criterion(admin_client, exams["first"]).status_code == 302
    assert len(criteria_of(app, exams["first"])) == 1


# Access control


def test_logged_out_users_are_redirected(app, client, exams):
    criterion_id = make_criterion(app, exams["first"])
    token = csrf_token(client)

    for path, method in [
        (f"/admin/examinations/{exams['first']}/criteria", "post"),
        (f"/admin/criteria/{criterion_id}/edit", "get"),
        (f"/admin/criteria/{criterion_id}/delete", "post"),
    ]:
        response = getattr(client, method)(path, data={"csrf_token": token} if method == "post" else None)
        assert response.status_code == 302
        assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"
    assert len(criteria_of(app, exams["first"])) == 1


@pytest.mark.parametrize("role", ["student", "examiner"])
def test_other_roles_are_forbidden(app, client, users, exams, role):
    criterion_id = make_criterion(app, exams["first"])
    login(client, users[role])
    token = csrf_token(client, f"/{role}/dashboard")

    assert add_criterion(client, exams["first"], token=token, criterion_name="Depth").status_code == 403
    assert client.get(f"/admin/criteria/{criterion_id}/edit").status_code == 403
    assert client.post(f"/admin/criteria/{criterion_id}/edit",
                       data=edit_data(client, criterion_id, token=token, weightage="5")).status_code == 403
    assert delete(client, criterion_id, token=token).status_code == 403
    [criterion] = criteria_of(app, exams["first"])
    assert criterion.weightage == 40


def test_deactivated_admin_is_locked_out(app, admin_client, exams, users):
    token = csrf_token(admin_client, edit_page(exams["first"]))
    with app.app_context():
        User.query.filter_by(email=users["admin"]).one().is_active = False
        db.session.commit()

    response = add_criterion(admin_client, exams["first"], token=token)

    assert response.headers["Location"].startswith("/login")
    assert criteria_of(app, exams["first"]) == []


# CSRF and methods


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_mutations_require_valid_csrf_token(app, admin_client, exams, token):
    criterion_id = make_criterion(app, exams["first"])

    assert add_criterion(admin_client, exams["first"], token=token, criterion_name="Depth").status_code == 400
    assert admin_client.post(f"/admin/criteria/{criterion_id}/edit",
                             data=edit_data(admin_client, criterion_id, token=token, weightage="5")).status_code == 400
    assert delete(admin_client, criterion_id, token=token).status_code == 400
    [criterion] = criteria_of(app, exams["first"])
    assert criterion.weightage == 40


def test_get_requests_cannot_change_criteria(app, admin_client, exams):
    criterion_id = make_criterion(app, exams["first"])

    assert admin_client.get(f"/admin/examinations/{exams['first']}/criteria").status_code == 405
    assert admin_client.get(f"/admin/criteria/{criterion_id}/delete").status_code == 405
    admin_client.get(f"/admin/criteria/{criterion_id}/edit?weightage=5&criterion_name=Changed")

    [criterion] = criteria_of(app, exams["first"])
    assert (criterion.criterion_name, criterion.weightage) == ("Clarity", 40)
