"""Examiner evaluation (Milestone 5A-2).

The app's clock is pinned to 12:00 IST on 10 Jan 2030 (06:30 UTC). The rubric
is Clarity (out of 10, 40%) + Depth (out of 20, 60%) on a 50-mark examination.
"""

from datetime import date, datetime, time, timedelta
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

FIXED_UTC = datetime(2030, 1, 10, 6, 30)  # 12:00 IST
TODAY = date(2030, 1, 10)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: FIXED_UTC)


@pytest.fixture
def world(app, users, create_user):
    other_examiner = create_user("other.examiner@example.com", role="examiner", name="Other Examiner",
                                 approval_status="approved")
    student_ids = {
        "started": None,
        "later": create_user("later@example.com", name="Later Student"),
        "other": create_user("other@example.com", name="Other Student"),
        "cancelled": create_user("cancelled@example.com", name="Cancelled Student"),
    }
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        student_ids["started"] = User.query.filter_by(email=users["student"]).one().id
        exam = Examination(
            course=Course(code="MAD1", name="Modern Application Development I"),
            name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50,
        )
        db.session.add(exam)
        db.session.flush()
        clarity = RubricCriterion(examination=exam, criterion_name="Clarity", maximum_marks=10, weightage=40)
        depth = RubricCriterion(examination=exam, criterion_name="Depth", maximum_marks=20, weightage=60)
        db.session.add_all([
            clarity, depth,
            ExaminerAssignment(examination=exam, examiner=examiner),
            ExaminerAssignment(examination_id=exam.id, examiner_id=other_examiner),
        ])

        def slot(examiner_id, start):
            s = ExaminationSlot(
                examination_id=exam.id, examiner_id=examiner_id, exam_date=TODAY,
                start_time=start, end_time=(datetime.combine(TODAY, start) + timedelta(minutes=30)).time(),
                capacity=5,
            )
            db.session.add(s)
            return s

        started = slot(examiner.id, time(11, 0))
        later = slot(examiner.id, time(12, 30))
        other_slot = slot(other_examiner, time(11, 0))
        db.session.flush()

        def book(student_key, slot_obj):
            b = Booking(student_id=student_ids[student_key], slot=slot_obj)
            db.session.add(b)
            return b

        bookings = {
            "started": book("started", started),
            "later": book("later", later),
            "other": book("other", other_slot),
            "cancelled": book("cancelled", started),
        }
        db.session.flush()
        bookings["cancelled"].cancel()
        db.session.commit()
        return {
            "exam": exam.id,
            "clarity": clarity.id,
            "depth": depth.id,
            "examiner": examiner.id,
            "bookings": {k: b.id for k, b in bookings.items()},
        }


@pytest.fixture
def examiner_client(client, users, world):
    login(client, users["examiner"])
    return client


def students_page(exam_id):
    return f"/examiner/examinations/{exam_id}/students"


def evaluate_page(booking_id):
    return f"/examiner/bookings/{booking_id}/evaluate"


def post_evaluation(client, world, booking_key="started", clarity="", depth="", remarks="", action="draft",
                    token="from-page"):
    booking_id = world["bookings"][booking_key]
    data = {
        f"score_{world['clarity']}": clarity,
        f"score_{world['depth']}": depth,
        "remarks": remarks,
    }
    data["submit_evaluation" if action == "submit" else "save_draft"] = "1"
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, students_page(world["exam"]))
    elif token is not None:
        data["csrf_token"] = token
    return client.post(evaluate_page(booking_id), data=data)


def evaluation_of(app, booking_id):
    with app.app_context():
        evaluation = Evaluation.query.filter_by(booking_id=booking_id).first()
        if evaluation is None:
            return None
        scores = {s.rubric_criterion_id: s.marks_awarded for s in evaluation.scores}
        return {
            "status": evaluation.status,
            "total": evaluation.total_marks,
            "remarks": evaluation.remarks,
            "evaluated_at": evaluation.evaluated_at,
            "scores": scores,
            "count": Evaluation.query.filter_by(booking_id=booking_id).count(),
        }


def booking_status(app, booking_id):
    with app.app_context():
        return db.session.get(Booking, booking_id).status


# Students list


def test_students_list_shows_only_own_active_bookings(examiner_client, world):
    html = examiner_client.get(students_page(world["exam"])).get_data(as_text=True)

    assert "Test User" in html  # the booked student on the started slot
    assert "Later Student" in html
    assert "Other Student" not in html  # another examiner's slot
    assert "Cancelled Student" not in html
    assert "Not started" in html


def test_evaluate_link_only_for_started_slots(examiner_client, world):
    html = examiner_client.get(students_page(world["exam"])).get_data(as_text=True)

    assert f'href="{evaluate_page(world["bookings"]["started"])}"' in html
    assert f'href="{evaluate_page(world["bookings"]["later"])}"' not in html
    assert "Slot not started" in html


def test_students_page_requires_assignment(app, examiner_client, world):
    with app.app_context():
        ExaminerAssignment.query.filter_by(examination_id=world["exam"], examiner_id=world["examiner"]).delete()
        db.session.commit()

    assert examiner_client.get(students_page(world["exam"])).status_code == 404
    assert examiner_client.get(students_page(99999)).status_code == 404


def test_slots_page_and_dashboard_link_to_students(examiner_client, world):
    link = f'href="{students_page(world["exam"])}"'
    assert link in examiner_client.get("/examiner/dashboard").get_data(as_text=True)
    assert link in examiner_client.get(f"/examiner/examinations/{world['exam']}/slots").get_data(as_text=True)


# Opening the form


def test_examiner_can_open_evaluation_form(examiner_client, world):
    html = examiner_client.get(evaluate_page(world["bookings"]["started"])).get_data(as_text=True)

    assert "Evaluate Test User" in html
    assert f'name="score_{world["clarity"]}"' in html and f'name="score_{world["depth"]}"' in html
    assert "Save draft" in html and "Submit evaluation" in html


@pytest.mark.parametrize("booking_key", ["other", "cancelled"])
def test_other_examiners_or_cancelled_bookings_return_404(app, examiner_client, world, booking_key):
    booking_id = world["bookings"][booking_key]

    assert examiner_client.get(evaluate_page(booking_id)).status_code == 404
    assert post_evaluation(examiner_client, world, booking_key, clarity="5", depth="5").status_code == 404
    assert evaluation_of(app, booking_id) is None


def test_unknown_booking_returns_404(examiner_client):
    assert examiner_client.get(evaluate_page(99999)).status_code == 404


# Timing


def test_evaluation_refused_before_slot_starts(app, examiner_client, world):
    response = examiner_client.get(evaluate_page(world["bookings"]["later"]))
    assert response.status_code == 302

    post_evaluation(examiner_client, world, "later", clarity="5", depth="5")

    assert evaluation_of(app, world["bookings"]["later"]) is None
    assert "once their slot has started" in examiner_client.get(students_page(world["exam"])).get_data(as_text=True)


def test_evaluation_allowed_at_exact_slot_start(app, examiner_client, world, monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: datetime(2030, 1, 10, 7, 0))  # 12:30 IST

    assert examiner_client.get(evaluate_page(world["bookings"]["later"])).status_code == 200
    post_evaluation(examiner_client, world, "later", clarity="5")
    assert evaluation_of(app, world["bookings"]["later"])["status"] == "draft"


# Rubric readiness


@pytest.mark.parametrize("remove", [["depth"], ["clarity", "depth"]], ids=["60_percent_missing", "empty"])
def test_evaluation_refused_until_rubric_totals_100(app, examiner_client, world, remove):
    with app.app_context():
        for key in remove:
            db.session.delete(db.session.get(RubricCriterion, world[key]))
        db.session.commit()

    assert examiner_client.get(evaluate_page(world["bookings"]["started"])).status_code == 302
    post_evaluation(examiner_client, world, clarity="5")

    assert evaluation_of(app, world["bookings"]["started"]) is None
    html = examiner_client.get(students_page(world["exam"])).get_data(as_text=True)
    assert "criteria totalling exactly 100%" in html


# Drafts


def test_partial_draft_is_saved_without_total(app, examiner_client, world):
    response = post_evaluation(examiner_client, world, clarity="7", remarks=" Good start ")

    assert response.status_code == 302
    assert response.headers["Location"] == evaluate_page(world["bookings"]["started"])
    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert evaluation["status"] == "draft"
    assert evaluation["total"] is None
    assert evaluation["scores"] == {world["clarity"]: 7}
    assert evaluation["remarks"] == "Good start"
    assert evaluation["evaluated_at"] is None
    assert booking_status(app, world["bookings"]["started"]) == "booked"
    html = examiner_client.get(evaluate_page(world["bookings"]["started"])).get_data(as_text=True)
    assert "Draft saved." in html
    assert 'value="7.0"' in html or 'value="7"' in html


def test_draft_can_be_updated_without_duplicates(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="7")
    post_evaluation(examiner_client, world, clarity="8", depth="12")

    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert evaluation["count"] == 1
    assert evaluation["scores"] == {world["clarity"]: 8, world["depth"]: 12}
    with app.app_context():
        assert EvaluationScore.query.count() == 2


def test_clearing_a_draft_field_removes_that_score(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="7", depth="12")
    post_evaluation(examiner_client, world, clarity="", depth="12")

    assert evaluation_of(app, world["bookings"]["started"])["scores"] == {world["depth"]: 12}


def test_empty_draft_can_be_saved(app, examiner_client, world):
    post_evaluation(examiner_client, world)

    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["status"], evaluation["scores"]) == ("draft", {})


def test_draft_locks_the_rubric(app, examiner_client, users, world):
    post_evaluation(examiner_client, world, clarity="7")

    admin_client = app.test_client()
    login(admin_client, users["admin"])
    html = admin_client.get(f"/admin/examinations/{world['exam']}/edit").get_data(as_text=True)
    assert "The rubric is locked because this examination already has evaluations." in html


# Score validation


@pytest.mark.parametrize(
    "clarity, message",
    [
        ("-1", "Enter marks from 0 to 10."),
        ("10.5", "Enter marks from 0 to 10."),
        ("abc", "Not a valid float value."),
        ("nan", "Enter a real number."),
        ("inf", "Enter a real number."),
    ],
)
@pytest.mark.parametrize("action", ["draft", "submit"])
def test_invalid_scores_are_rejected(app, examiner_client, world, clarity, message, action):
    response = post_evaluation(examiner_client, world, clarity=clarity, depth="10", action=action)

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert evaluation_of(app, world["bookings"]["started"]) is None
    assert booking_status(app, world["bookings"]["started"]) == "booked"


def test_boundary_scores_are_accepted(app, examiner_client, world):
    response = post_evaluation(examiner_client, world, clarity="0", depth="20", action="submit")

    assert response.status_code == 302
    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert evaluation["scores"] == {world["clarity"]: 0, world["depth"]: 20}
    assert evaluation["total"] == 30  # 0% of 40% + 100% of 60% of 50


def test_remarks_length_is_limited(app, examiner_client, world):
    response = post_evaluation(examiner_client, world, clarity="5", remarks="x" * 2001)

    assert response.status_code == 200
    assert "Field cannot be longer than 2000 characters." in response.get_data(as_text=True)
    assert evaluation_of(app, world["bookings"]["started"]) is None


# Submitting


def test_submit_requires_every_criterion(app, examiner_client, world):
    response = post_evaluation(examiner_client, world, clarity="7", action="submit")

    assert response.status_code == 200
    assert "A score is required to submit." in response.get_data(as_text=True)
    assert evaluation_of(app, world["bookings"]["started"]) is None
    assert booking_status(app, world["bookings"]["started"]) == "booked"


def test_submit_after_partial_draft_still_requires_every_criterion(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="7")

    post_evaluation(examiner_client, world, clarity="7", action="submit")

    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["status"], evaluation["total"]) == ("draft", None)


def test_submit_calculates_weighted_total_and_completes_booking(app, examiner_client, world):
    response = post_evaluation(examiner_client, world, clarity="7", depth="15", remarks="Well done", action="submit")

    assert response.status_code == 302
    assert response.headers["Location"] == students_page(world["exam"])
    evaluation = evaluation_of(app, world["bookings"]["started"])
    # 7/10 * 40% * 50 = 14, 15/20 * 60% * 50 = 22.5
    assert evaluation["total"] == 36.5
    assert evaluation["status"] == "submitted"
    assert evaluation["evaluated_at"] == FIXED_UTC
    assert evaluation["remarks"] == "Well done"
    assert booking_status(app, world["bookings"]["started"]) == "completed"
    html = examiner_client.get(students_page(world["exam"])).get_data(as_text=True)
    assert "Evaluation for Test User submitted." in html
    assert "Submitted" in html


def test_weighted_total_is_rounded_to_two_places(app, examiner_client, world):
    with app.app_context():
        db.session.get(RubricCriterion, world["clarity"]).maximum_marks = 3
        db.session.commit()

    post_evaluation(examiner_client, world, clarity="1", depth="20", action="submit")

    # 1/3 * 40% * 50 = 6.666..., plus 30 = 36.666... -> 36.67
    assert evaluation_of(app, world["bookings"]["started"])["total"] == 36.67


def test_absent_student_recorded_as_zero_with_remark(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="0", depth="0", remarks="Absent", action="submit")

    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["total"], evaluation["remarks"], evaluation["status"]) == (0, "Absent", "submitted")


def test_submitted_booking_cannot_be_cancelled_by_student(app, client, users, world):
    examiner_client = app.test_client()
    login(examiner_client, users["examiner"])
    post_evaluation(examiner_client, world, clarity="7", depth="15", action="submit")
    login(client, users["student"])

    client.post(f"/student/bookings/{world['bookings']['started']}/cancel",
                data={"csrf_token": csrf_token(client, "/student/dashboard")})

    assert booking_status(app, world["bookings"]["started"]) == "completed"


# Locks after submission or publication


def test_submitted_evaluation_is_read_only(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="7", depth="15", action="submit")

    html = examiner_client.get(evaluate_page(world["bookings"]["started"])).get_data(as_text=True)
    assert "can no longer be edited" in html
    assert "Weighted total: 36.5 / 50" in html
    assert "Submit evaluation" not in html

    response = post_evaluation(examiner_client, world, clarity="1", depth="1", action="submit")
    assert response.status_code == 302
    post_evaluation(examiner_client, world, clarity="1", depth="1")
    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["status"], evaluation["total"]) == ("submitted", 36.5)
    assert evaluation["scores"] == {world["clarity"]: 7, world["depth"]: 15}


def test_published_evaluation_is_locked(app, examiner_client, world):
    post_evaluation(examiner_client, world, clarity="7", depth="15", action="submit")
    with app.app_context():
        Evaluation.query.one().status = "published"
        db.session.commit()

    assert "This evaluation is published" in examiner_client.get(
        evaluate_page(world["bookings"]["started"])
    ).get_data(as_text=True)
    post_evaluation(examiner_client, world, clarity="1", depth="1")
    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["status"], evaluation["total"]) == ("published", 36.5)


def test_submitted_evaluation_viewable_even_if_slot_logic_changes(app, examiner_client, world, monkeypatch):
    post_evaluation(examiner_client, world, clarity="7", depth="15", action="submit")
    monkeypatch.setattr("backend.controllers.utcnow", lambda: datetime(2030, 1, 9))  # before the slot

    assert examiner_client.get(evaluate_page(world["bookings"]["started"])).status_code == 200


# Transaction safety


def test_model_error_rolls_back_everything(app, examiner_client, world, monkeypatch):
    post_evaluation(examiner_client, world, clarity="7")
    # A total above the examination maximum makes the model reject the save.
    monkeypatch.setattr("backend.controllers.weighted_total", lambda exam, criteria, marks: 999)

    response = post_evaluation(examiner_client, world, clarity="7", depth="15", action="submit")

    assert response.status_code == 200
    evaluation = evaluation_of(app, world["bookings"]["started"])
    assert (evaluation["status"], evaluation["total"]) == ("draft", None)
    assert evaluation["scores"] == {world["clarity"]: 7}
    assert booking_status(app, world["bookings"]["started"]) == "booked"
    assert "Could not save the evaluation" in response.get_data(as_text=True)


# Access control


def test_logged_out_users_are_redirected(app, client, world):
    for path in (students_page(world["exam"]), evaluate_page(world["bookings"]["started"])):
        response = client.get(path)
        assert response.status_code == 302
        assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"
    post_evaluation(client, world, clarity="5", depth="5", token=csrf_token(client))
    assert evaluation_of(app, world["bookings"]["started"]) is None


@pytest.mark.parametrize("role", ["admin", "student"])
def test_other_roles_are_forbidden(app, client, users, world, role):
    login(client, users[role])
    token = csrf_token(client, f"/{role}/dashboard")

    assert client.get(students_page(world["exam"])).status_code == 403
    assert client.get(evaluate_page(world["bookings"]["started"])).status_code == 403
    assert post_evaluation(client, world, clarity="5", depth="5", token=token).status_code == 403
    assert evaluation_of(app, world["bookings"]["started"]) is None


@pytest.mark.parametrize(
    "change", [{"approval_status": "pending"}, {"approval_status": "rejected"}, {"is_active": False}]
)
def test_examiner_losing_approval_is_locked_out(app, examiner_client, world, change):
    token = csrf_token(examiner_client, students_page(world["exam"]))
    with app.app_context():
        user = db.session.get(User, world["examiner"])
        for key, value in change.items():
            setattr(user, key, value)
        db.session.commit()

    response = post_evaluation(examiner_client, world, clarity="5", depth="5", token=token)

    assert response.headers["Location"].startswith("/login")
    assert evaluation_of(app, world["bookings"]["started"]) is None


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_evaluation_requires_valid_csrf_token(app, examiner_client, world, token):
    assert post_evaluation(examiner_client, world, clarity="5", depth="5", token=token).status_code == 400
    assert evaluation_of(app, world["bookings"]["started"]) is None


def test_get_does_not_save(app, examiner_client, world):
    examiner_client.get(
        f"{evaluate_page(world['bookings']['started'])}?score_{world['clarity']}=5&submit_evaluation=1"
    )

    assert evaluation_of(app, world["bookings"]["started"]) is None
