"""Admin evaluation progress, result publication and examination edit locks (Milestone 5A-3).

The app's clock is pinned to 06:30 UTC on 21 Jan 2030, after the booking window
(1-20 Jan 2030 UTC) has closed. Slots took place on 15 Jan 2030.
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
    ExaminerAssignment,
    RubricCriterion,
    User,
    db,
)

FIXED_UTC = datetime(2030, 1, 21, 6, 30)
BOOKING_END = datetime(2030, 1, 20)
EVALUATED_AT = datetime(2030, 1, 15, 12, 0)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: FIXED_UTC)


def set_clock(monkeypatch, value):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: value)


@pytest.fixture
def world(app, users, create_user):
    """One exam with three active bookings and one cancelled booking; returns ids."""
    student_ids = [
        None,
        create_user("ana@example.com", name="Ana"),
        create_user("ben@example.com", name="Ben"),
        create_user("cat@example.com", name="Cancelled Cat"),
    ]
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        student_ids[0] = User.query.filter_by(email=users["student"]).one().id
        course = Course(code="MAD1", name="Modern Application Development I")
        other_course = Course(code="DBMS", name="Database Systems")
        exam = Examination(
            course=course, name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50,
            slot_creation_start=datetime(2029, 12, 20), slot_creation_end=datetime(2029, 12, 31),
            booking_start=datetime(2030, 1, 1), booking_end=BOOKING_END, status="closed",
        )
        db.session.add_all([exam, other_course])
        db.session.flush()
        clarity = RubricCriterion(examination=exam, criterion_name="Clarity", maximum_marks=10, weightage=40)
        depth = RubricCriterion(examination=exam, criterion_name="Depth", maximum_marks=20, weightage=60)
        slot = ExaminationSlot(
            examination_id=exam.id, examiner_id=examiner.id, exam_date=date(2030, 1, 15),
            start_time=time(10, 0), end_time=time(10, 30), capacity=10,
        )
        db.session.add_all([clarity, depth, slot, ExaminerAssignment(examination=exam, examiner=examiner)])
        db.session.flush()
        bookings = [Booking(student_id=sid, slot=slot) for sid in student_ids]
        db.session.add_all(bookings)
        db.session.flush()
        bookings[3].cancel()
        db.session.commit()
        return {
            "exam": exam.id,
            "course": course.id,
            "other_course": other_course.id,
            "criteria": [clarity.id, depth.id],
            "bookings": [b.id for b in bookings[:3]],
            "cancelled": bookings[3].id,
        }


def evaluate(app, world, booking_index, status="submitted"):
    """Store an evaluation directly, as the examiner workflow would have."""
    with app.app_context():
        booking = db.session.get(Booking, world["bookings"][booking_index])
        evaluation = Evaluation(booking=booking, status=status)
        if status != "draft":
            evaluation.total_marks = 36.5
            evaluation.evaluated_at = EVALUATED_AT
            booking.status = "completed"
        db.session.add(evaluation)
        db.session.flush()
        for criterion_id, marks in zip(world["criteria"], (7, 15)):
            db.session.add(EvaluationScore(evaluation=evaluation, rubric_criterion_id=criterion_id, marks_awarded=marks))
        db.session.commit()
        return evaluation.id


def evaluate_all(app, world):
    return [evaluate(app, world, i) for i in range(3)]


def results_page(exam_id):
    return f"/admin/examinations/{exam_id}/results"


def publish(client, exam_id, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, "/admin/dashboard")
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/admin/examinations/{exam_id}/publish", data=data)


def snapshot(app, exam_id):
    """Everything publication may or may not touch, for before/after comparisons."""
    with app.app_context():
        exam = db.session.get(Examination, exam_id)
        evaluations = (
            Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
            .filter(Booking.examination_id == exam_id).order_by(Evaluation.id).all()
        )
        return {
            "published": exam.results_published,
            "exam_status": exam.status,
            "evaluations": [(e.status, e.published_at, e.evaluated_at, e.total_marks) for e in evaluations],
            "bookings": [(b.id, b.status) for b in Booking.query.order_by(Booking.id)],
            "scores": [(s.id, s.marks_awarded) for s in EvaluationScore.query.order_by(EvaluationScore.id)],
        }


def card(count, label):
    return f'<div class="h4 mb-0">{count}</div><div class="small text-muted">{label}</div>'


# Progress page


def test_progress_counts_and_outstanding_rows(app, admin_client, world):
    evaluate(app, world, 0, "submitted")
    evaluate(app, world, 1, "draft")

    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)

    assert card(3, "Eligible bookings") in html
    assert card(1, "Submitted") in html
    assert card(1, "Drafts") in html
    assert card(1, "Not started") in html
    assert card(2, "Outstanding") in html
    assert card(1, "Cancelled (excluded)") in html
    assert html.count("Needs evaluation") == 2
    assert "Cancelled Cat" not in html
    assert "Ana" in html and "Ben" in html and "36.5" in html


def test_each_booking_listed_once(app, admin_client, world):
    evaluate_all(app, world)

    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)

    assert html.count("ana@example.com") == 1
    assert card(3, "Eligible bookings") in html and card(3, "Submitted") in html


def test_links_to_progress_page(admin_client, world):
    link = f'href="{results_page(world["exam"])}"'
    assert link in admin_client.get("/admin/examinations").get_data(as_text=True)
    assert link in admin_client.get(f"/admin/examinations/{world['exam']}/edit").get_data(as_text=True)


def test_unknown_examination_returns_404(admin_client):
    assert admin_client.get(results_page(99999)).status_code == 404
    assert publish(admin_client, 99999).status_code == 404


# Blocked publication


@pytest.mark.parametrize(
    "now",
    [datetime(2030, 1, 19, 12, 0), BOOKING_END],
    ids=["window_open", "exactly_at_booking_end"],
)
def test_publication_blocked_while_booking_window_open(app, admin_client, world, monkeypatch, now):
    evaluate_all(app, world)
    set_clock(monkeypatch, now)
    before = snapshot(app, world["exam"])

    publish(admin_client, world["exam"])

    assert snapshot(app, world["exam"]) == before
    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)
    assert "Results can be published only after the booking window closes" in html
    assert "Publish results</button>" not in html


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"booking_start": None, "booking_end": None}, "has no booking window"),
        ({"booking_start": datetime(2030, 2, 1), "booking_end": datetime(2030, 2, 10)}, "only after the booking window closes"),
    ],
    ids=["not_set", "upcoming"],
)
def test_publication_blocked_without_closed_window(app, admin_client, world, fields, message):
    evaluate_all(app, world)
    with app.app_context():
        exam = db.session.get(Examination, world["exam"])
        for key, value in fields.items():
            setattr(exam, key, value)
        db.session.commit()

    publish(admin_client, world["exam"])

    assert snapshot(app, world["exam"])["published"] is False
    assert message in admin_client.get(results_page(world["exam"])).get_data(as_text=True)


@pytest.mark.parametrize("missing", ["none", "draft"])
def test_publication_blocked_by_unsubmitted_evaluations(app, admin_client, world, missing):
    evaluate(app, world, 0)
    evaluate(app, world, 1)
    if missing == "draft":
        evaluate(app, world, 2, "draft")
    before = snapshot(app, world["exam"])

    response = publish(admin_client, world["exam"])

    assert response.status_code == 302
    assert snapshot(app, world["exam"]) == before
    assert "1 booking(s) still need a submitted evaluation." in admin_client.get(
        results_page(world["exam"])
    ).get_data(as_text=True)


def test_publication_blocked_with_zero_eligible_bookings(app, admin_client, world):
    with app.app_context():
        for booking_id in world["bookings"]:
            db.session.get(Booking, booking_id).cancel()
        db.session.commit()

    publish(admin_client, world["exam"])

    assert snapshot(app, world["exam"])["published"] is False
    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)
    assert "There are no bookings to publish results for." in html
    assert card(0, "Eligible bookings") in html


# Successful publication


def test_publication_publishes_every_submitted_evaluation(app, admin_client, world):
    evaluate_all(app, world)
    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)
    assert "Publish results</button>" in html
    before = snapshot(app, world["exam"])

    response = publish(admin_client, world["exam"])

    assert response.status_code == 302
    assert response.headers["Location"] == results_page(world["exam"])
    after = snapshot(app, world["exam"])
    assert after["published"] is True
    assert after["evaluations"] == [("published", FIXED_UTC, EVALUATED_AT, 36.5)] * 3
    # Lifecycle status, bookings and scores are untouched.
    assert after["exam_status"] == before["exam_status"] == "closed"
    assert after["bookings"] == before["bookings"]
    assert after["scores"] == before["scores"]
    html = admin_client.get(results_page(world["exam"])).get_data(as_text=True)
    assert "Results published for 3 student(s)." in html
    assert "Publish results</button>" not in html


def test_cancelled_booking_does_not_block_or_get_published(app, admin_client, world):
    evaluate_all(app, world)

    publish(admin_client, world["exam"])

    with app.app_context():
        assert db.session.get(Booking, world["cancelled"]).status == "cancelled"
        assert Evaluation.query.filter_by(booking_id=world["cancelled"]).first() is None
    assert snapshot(app, world["exam"])["published"] is True


def test_repeated_publication_is_rejected_without_changes(app, admin_client, world, monkeypatch):
    evaluate_all(app, world)
    publish(admin_client, world["exam"])
    first = snapshot(app, world["exam"])
    set_clock(monkeypatch, datetime(2030, 1, 22))

    response = publish(admin_client, world["exam"])

    assert response.status_code == 302
    assert snapshot(app, world["exam"]) == first
    assert "Results for this examination are already published." in admin_client.get(
        results_page(world["exam"])
    ).get_data(as_text=True)


def test_publication_is_atomic(app, admin_client, world, monkeypatch):
    ids = evaluate_all(app, world)
    before = snapshot(app, world["exam"])
    original = Evaluation.validate_integrity

    def fail_for_last(self, session):
        if self.id == ids[-1] and self.status == "published":
            raise ValueError("simulated failure")
        return original(self, session)

    monkeypatch.setattr(Evaluation, "validate_integrity", fail_for_last)

    response = publish(admin_client, world["exam"])

    assert response.status_code == 302
    assert snapshot(app, world["exam"]) == before  # none of the three were published
    assert "Results could not be published, so nothing was changed." in admin_client.get(
        results_page(world["exam"])
    ).get_data(as_text=True)


def test_published_evaluation_stays_locked_for_examiner(app, admin_client, users, world):
    evaluate_all(app, world)
    publish(admin_client, world["exam"])
    examiner = app.test_client()
    login(examiner, users["examiner"])
    path = f"/examiner/bookings/{world['bookings'][0]}/evaluate"

    assert "This evaluation is published" in examiner.get(path).get_data(as_text=True)
    examiner.post(path, data={
        f"score_{world['criteria'][0]}": "1", f"score_{world['criteria'][1]}": "1",
        "submit_evaluation": "1", "csrf_token": csrf_token(examiner, "/examiner/dashboard"),
    })
    assert snapshot(app, world["exam"])["evaluations"][0][0] == "published"


# Examination edit locks


def exam_form(client, world, **overrides):
    data = {
        "course_id": str(world["course"]),
        "name": "Viva 1",
        "exam_type": "Viva",
        "duration_minutes": "30",
        "maximum_marks": "50",
        "slot_creation_start": "2029-12-20T05:30",
        "slot_creation_end": "2029-12-31T05:30",
        "booking_start": "2030-01-01T05:30",
        "booking_end": "2030-01-20T05:30",
        "status": "closed",
        "csrf_token": csrf_token(client, f"/admin/examinations/{world['exam']}/edit"),
    }
    data.update(overrides)
    return data


def exam_values(app, exam_id):
    with app.app_context():
        e = db.session.get(Examination, exam_id)
        return {
            "course_id": e.course_id, "name": e.name, "duration_minutes": e.duration_minutes,
            "maximum_marks": e.maximum_marks, "booking_start": e.booking_start, "booking_end": e.booking_end,
            "status": e.status, "exam_type": e.exam_type,
        }


@pytest.mark.parametrize(
    "field, value",
    [
        ("maximum_marks", "60"),
        ("course_id", "other_course"),
        ("duration_minutes", "45"),
        ("booking_start", "2030-01-02T05:30"),
        ("booking_end", "2030-01-25T05:30"),
    ],
)
def test_locked_fields_cannot_change_once_evaluations_exist(app, admin_client, world, field, value):
    evaluate(app, world, 0, "draft")
    before = exam_values(app, world["exam"])
    if value == "other_course":
        value = str(world["other_course"])
    path = f"/admin/examinations/{world['exam']}/edit"

    response = admin_client.post(path, data=exam_form(admin_client, world, **{field: value}))

    assert response.status_code == 200
    assert "This cannot be changed once evaluations have started." in response.get_data(as_text=True)
    assert exam_values(app, world["exam"]) == before


def test_safe_fields_still_editable_once_evaluations_exist(app, admin_client, world):
    evaluate(app, world, 0, "draft")
    before = exam_values(app, world["exam"])
    path = f"/admin/examinations/{world['exam']}/edit"
    html = admin_client.get(path).get_data(as_text=True)
    assert "Evaluations have started, so the course, duration, maximum marks and booking window" in html

    response = admin_client.post(path, data=exam_form(admin_client, world, name="Viva 1 (final)",
                                                      exam_type="Oral", status="completed"))

    assert response.status_code == 302
    after = exam_values(app, world["exam"])
    assert (after["name"], after["exam_type"], after["status"]) == ("Viva 1 (final)", "Oral", "completed")
    for key in ("course_id", "duration_minutes", "maximum_marks", "booking_start", "booking_end"):
        assert after[key] == before[key]


def test_locked_fields_are_kept_exactly_when_unchanged(app, admin_client, world):
    # A window stored with seconds must survive a save of the unchanged form.
    with app.app_context():
        db.session.get(Examination, world["exam"]).booking_end = datetime(2030, 1, 20, 0, 0, 45)
        db.session.commit()
    evaluate(app, world, 0, "draft")
    path = f"/admin/examinations/{world['exam']}/edit"

    response = admin_client.post(path, data=exam_form(admin_client, world, name="Renamed"))

    assert response.status_code == 302
    assert exam_values(app, world["exam"])["booking_end"] == datetime(2030, 1, 20, 0, 0, 45)


def test_examination_without_evaluations_is_fully_editable(app, admin_client, world):
    path = f"/admin/examinations/{world['exam']}/edit"

    response = admin_client.post(path, data=exam_form(admin_client, world, maximum_marks="60", duration_minutes="45"))

    assert response.status_code == 302
    values = exam_values(app, world["exam"])
    assert (values["maximum_marks"], values["duration_minutes"]) == (60, 45)


def test_published_examination_is_read_only(app, admin_client, world):
    evaluate_all(app, world)
    publish(admin_client, world["exam"])
    before = exam_values(app, world["exam"])
    path = f"/admin/examinations/{world['exam']}/edit"

    html = admin_client.get(path).get_data(as_text=True)
    assert "Results are published, so this examination can no longer be edited." in html
    assert "<fieldset disabled>" in html
    assert "Save examination" not in html

    response = admin_client.post(path, data=exam_form(admin_client, world, name="Changed", status="draft"))

    assert response.status_code == 302
    assert response.headers["Location"] == path
    assert exam_values(app, world["exam"]) == before


# Access control, CSRF and methods


def test_logged_out_users_are_redirected(app, client, world):
    evaluate_all(app, world)
    path = results_page(world["exam"])
    response = client.get(path)
    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"

    response = publish(client, world["exam"], token=csrf_token(client))
    assert response.headers["Location"].startswith("/login")
    assert snapshot(app, world["exam"])["published"] is False


@pytest.mark.parametrize("role", ["student", "examiner"])
def test_other_roles_are_forbidden(app, client, users, world, role):
    evaluate_all(app, world)
    login(client, users[role])

    assert client.get(results_page(world["exam"])).status_code == 403
    assert publish(client, world["exam"], token=csrf_token(client, f"/{role}/dashboard")).status_code == 403
    assert snapshot(app, world["exam"])["published"] is False


def test_deactivated_admin_is_locked_out(app, admin_client, users, world):
    evaluate_all(app, world)
    token = csrf_token(admin_client, "/admin/dashboard")
    with app.app_context():
        User.query.filter_by(email=users["admin"]).one().is_active = False
        db.session.commit()

    response = publish(admin_client, world["exam"], token=token)

    assert response.headers["Location"].startswith("/login")
    assert snapshot(app, world["exam"])["published"] is False


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_publication_requires_valid_csrf_token(app, admin_client, world, token):
    evaluate_all(app, world)

    assert publish(admin_client, world["exam"], token=token).status_code == 400
    assert snapshot(app, world["exam"])["published"] is False


def test_get_requests_do_not_publish(app, admin_client, world):
    evaluate_all(app, world)
    before = snapshot(app, world["exam"])

    assert admin_client.get(f"/admin/examinations/{world['exam']}/publish").status_code == 405
    assert admin_client.get(results_page(world["exam"])).status_code == 200
    assert snapshot(app, world["exam"]) == before
