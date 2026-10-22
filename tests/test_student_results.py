"""Student results (Milestone 5A-4).

The clock is pinned after both booking windows have closed. Evaluations are
stored as the examiner workflow leaves them, then published through the real
admin publish route.
"""

from datetime import date, datetime, time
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

FIXED_UTC = datetime(2030, 1, 21, 6, 30)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: FIXED_UTC)


@pytest.fixture
def world(app, users, create_user):
    """Two closed examinations; our student is booked into both, a classmate into the first."""
    classmate = create_user("classmate@example.com", name="Classmate")
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        student = User.query.filter_by(email=users["student"]).one()
        ids = {"student": student.id, "classmate": classmate, "bookings": {}, "criteria": {}}

        def exam(code, course_name, name, maximum_marks, day):
            e = Examination(
                course=Course(code=code, name=course_name), name=name, exam_type="Viva",
                duration_minutes=30, maximum_marks=maximum_marks,
                booking_start=datetime(2030, 1, 1), booking_end=datetime(2030, 1, 20),
            )
            db.session.add(e)
            db.session.flush()
            clarity = RubricCriterion(examination=e, criterion_name="Clarity", maximum_marks=10, weightage=40,
                                      description="Explains ideas clearly")
            depth = RubricCriterion(examination=e, criterion_name="Depth", maximum_marks=20, weightage=60)
            slot = ExaminationSlot(examination_id=e.id, examiner_id=examiner.id, exam_date=day,
                                   start_time=time(10, 0), end_time=time(10, 30), capacity=5)
            db.session.add_all([clarity, depth, slot])
            db.session.flush()
            ids["criteria"][code] = (clarity.id, depth.id)
            return e, slot

        mad, mad_slot = exam("MAD1", "Modern Application Development I", "Viva 1", 50, date(2030, 1, 15))
        dbms, dbms_slot = exam("DBMS", "Database Systems", "Quiz 2", 20, date(2030, 1, 16))
        for key, student_id, slot in [("mad", student.id, mad_slot), ("dbms", student.id, dbms_slot),
                                      ("classmate", classmate, mad_slot)]:
            booking = Booking(student_id=student_id, slot=slot)
            db.session.add(booking)
            db.session.flush()
            ids["bookings"][key] = booking.id
        db.session.commit()
        ids["exams"] = {"mad": mad.id, "dbms": dbms.id}
        ids["courses"] = {"mad": mad.course_id}
        return ids


def store_evaluation(app, world, key, marks=(7, 15), total=36.5, remarks="Well explained.", status="submitted"):
    """Save an evaluation as the examiner workflow would (scores, total, booking completed)."""
    code = "DBMS" if key == "dbms" else "MAD1"
    with app.app_context():
        booking = db.session.get(Booking, world["bookings"][key])
        evaluation = Evaluation(booking=booking, status=status, remarks=remarks)
        if status != "draft":
            evaluation.total_marks = total
            evaluation.evaluated_at = datetime(2030, 1, 15, 12, 0)
            booking.status = "completed"
        db.session.add(evaluation)
        db.session.flush()
        for criterion_id, value in zip(world["criteria"][code], marks):
            db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion_id=criterion_id, marks_awarded=value))
        db.session.commit()
        return evaluation.id


def publish(app, users, exam_id):
    admin = app.test_client()
    login(admin, users["admin"])
    response = admin.post(f"/admin/examinations/{exam_id}/publish",
                          data={"csrf_token": csrf_token(admin, "/admin/dashboard")})
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Examination, exam_id).results_published is True


@pytest.fixture
def published_mad(app, users, world):
    """Viva 1 published: our student 36.5/50, classmate 12/50."""
    mine = store_evaluation(app, world, "mad")
    theirs = store_evaluation(app, world, "classmate", marks=(2, 5), total=12, remarks="Classmate remark")
    publish(app, users, world["exams"]["mad"])
    return {"mine": mine, "theirs": theirs}


@pytest.fixture
def student_client(client, users, world):
    login(client, users["student"])
    return client


def detail(evaluation_id):
    return f"/student/results/{evaluation_id}"


def page(client, path):
    return client.get(path).get_data(as_text=True)


# Listing


def test_student_sees_own_published_result(student_client, world, published_mad):
    html = page(student_client, "/student/results")

    assert "My results (1)" in html
    assert "MAD1" in html and "Modern Application Development I" in html and "Viva 1" in html
    assert "15 Jan 2030, 10:00" in html
    assert "<strong>36.5</strong> / 50" in html
    assert "Well explained." in html
    assert f'href="{detail(published_mad["mine"])}"' in html


def test_other_students_results_are_not_listed(student_client, world, published_mad):
    html = page(student_client, "/student/results")

    assert "Classmate remark" not in html
    assert "<strong>12</strong>" not in html
    assert f'href="{detail(published_mad["theirs"])}"' not in html


def test_results_listed_newest_first(app, users, student_client, world, published_mad, monkeypatch):
    store_evaluation(app, world, "dbms", marks=(5, 10), total=8)
    monkeypatch.setattr("backend.controllers.utcnow", lambda: datetime(2030, 1, 22))
    publish(app, users, world["exams"]["dbms"])

    html = page(student_client, "/student/results")

    assert "My results (2)" in html
    assert html.index("Quiz 2") < html.index("Viva 1")


def test_empty_state(student_client, world):
    html = page(student_client, "/student/results")

    assert "My results (0)" in html
    assert "No results have been published for you yet." in html


# Unpublished results stay hidden


@pytest.mark.parametrize("status", ["draft", "submitted"])
def test_unpublished_evaluations_are_hidden(app, student_client, world, status):
    evaluation_id = store_evaluation(app, world, "mad", status=status)

    assert "No results have been published for you yet." in page(student_client, "/student/results")
    assert student_client.get(detail(evaluation_id)).status_code == 404


def test_published_evaluation_hidden_while_exam_flag_is_false(app, student_client, world):
    evaluation_id = store_evaluation(app, world, "mad", status="published")  # exam flag still False

    assert "My results (0)" in page(student_client, "/student/results")
    assert student_client.get(detail(evaluation_id)).status_code == 404


def test_submitted_evaluation_hidden_even_if_exam_flag_is_true(app, student_client, world):
    evaluation_id = store_evaluation(app, world, "mad", status="submitted")
    with app.app_context():
        db.session.get(Examination, world["exams"]["mad"]).results_published = True
        db.session.commit()

    assert "My results (0)" in page(student_client, "/student/results")
    assert student_client.get(detail(evaluation_id)).status_code == 404


def test_only_published_exam_is_shown(app, student_client, world, published_mad):
    store_evaluation(app, world, "dbms", marks=(5, 10), total=8, remarks="DBMS remark")  # submitted, not published

    html = page(student_client, "/student/results")

    assert "My results (1)" in html
    assert "Quiz 2" not in html and "DBMS remark" not in html


# Details


def test_detail_shows_stored_total_and_criterion_scores(student_client, world, published_mad):
    html = page(student_client, detail(published_mad["mine"]))

    assert "Total: 36.5 / 50" in html
    assert "Clarity" in html and "Explains ideas clearly" in html
    assert "7 / 10" in html and "40%" in html
    assert "Depth" in html and "15 / 20" in html and "60%" in html
    assert "Well explained." in html
    assert "with Test User" in html  # examiner name from the users fixture
    assert "published 21 Jan 2030, 12:00" in html


def test_detail_shows_stored_total_without_recalculating(app, users, student_client, world):
    # Deliberately store a total that differs from what the scores would give.
    evaluation_id = store_evaluation(app, world, "mad", total=40)
    store_evaluation(app, world, "classmate")
    publish(app, users, world["exams"]["mad"])

    assert "Total: 40 / 50" in page(student_client, detail(evaluation_id))
    with app.app_context():
        assert db.session.get(Evaluation, evaluation_id).total_marks == 40


def test_detail_without_remarks(app, users, student_client, world):
    evaluation_id = store_evaluation(app, world, "mad", remarks=None)
    store_evaluation(app, world, "classmate")
    publish(app, users, world["exams"]["mad"])

    assert "No remarks." in page(student_client, detail(evaluation_id))
    assert "—" in page(student_client, "/student/results")


def test_absent_student_sees_zero_and_absent(app, users, student_client, world):
    evaluation_id = store_evaluation(app, world, "mad", marks=(0, 0), total=0, remarks="Absent")
    store_evaluation(app, world, "classmate")
    publish(app, users, world["exams"]["mad"])

    html = page(student_client, detail(evaluation_id))
    assert "Total: 0 / 50" in html
    assert "Absent" in html


def test_archived_course_results_remain_visible(app, student_client, world, published_mad):
    with app.app_context():
        db.session.get(Course, world["courses"]["mad"]).status = "archived"
        db.session.commit()

    assert "Viva 1" in page(student_client, "/student/results")
    assert student_client.get(detail(published_mad["mine"])).status_code == 200


# Ownership and unknown ids


def test_other_students_result_returns_404(student_client, world, published_mad):
    assert student_client.get(detail(published_mad["theirs"])).status_code == 404


def test_unknown_result_returns_404(student_client, world):
    assert student_client.get(detail(99999)).status_code == 404


def test_viewing_results_changes_nothing(app, student_client, world, published_mad):
    def snapshot():
        with app.app_context():
            return [(e.id, e.status, e.total_marks, e.published_at, e.remarks) for e in Evaluation.query.order_by(Evaluation.id)]

    before = snapshot()
    page(student_client, "/student/results")
    page(student_client, detail(published_mad["mine"]))
    assert snapshot() == before


# Dashboard and navigation


def test_dashboard_card_and_nav_link(app, users, student_client, world):
    html = page(student_client, "/student/dashboard")
    assert "0 published results." in html
    assert 'href="/student/results"' in html

    store_evaluation(app, world, "mad")
    store_evaluation(app, world, "classmate")
    publish(app, users, world["exams"]["mad"])

    assert "1 published result." in page(student_client, "/student/dashboard")


@pytest.mark.parametrize("role", ["admin", "examiner"])
def test_results_link_only_for_students(client, users, world, role):
    login(client, users[role])

    assert 'href="/student/results"' not in page(client, f"/{role}/dashboard")


# Access control


def test_logged_out_users_are_redirected(client, world, published_mad):
    for path in ("/student/results", detail(published_mad["mine"])):
        response = client.get(path)
        assert response.status_code == 302
        assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


@pytest.mark.parametrize("role", ["admin", "examiner"])
def test_other_roles_are_forbidden(client, users, world, published_mad, role):
    login(client, users[role])

    assert client.get("/student/results").status_code == 403
    assert client.get(detail(published_mad["mine"])).status_code == 403


def test_deactivated_student_is_locked_out(app, student_client, world, published_mad):
    with app.app_context():
        db.session.get(User, world["student"]).is_active = False
        db.session.commit()

    response = student_client.get(detail(published_mad["mine"]))
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")


def test_result_routes_are_read_only(student_client, world, published_mad):
    token = csrf_token(student_client, "/student/dashboard")
    assert student_client.post("/student/results", data={"csrf_token": token}).status_code == 405
    assert student_client.post(detail(published_mad["mine"]), data={"csrf_token": token}).status_code == 405
