"""Examiner slot management.

Slot-creation windows are set relative to the real current time (UTC), so no
clock mocking is needed. Slot dates are local (IST) wall-clock values.
"""

from datetime import date, datetime, time, timedelta
from urllib.parse import quote

import pytest
from helpers import csrf_token, login

from backend.models import (
    Booking,
    Course,
    Examination,
    ExaminationSlot,
    ExaminerAssignment,
    User,
    db,
    utcnow,
)

IST = timedelta(minutes=330)
FUTURE = (utcnow() + IST).date() + timedelta(days=7)


def window(state):
    now = utcnow()
    return {
        "open": (now - timedelta(days=1), now + timedelta(days=1)),
        "upcoming": (now + timedelta(days=1), now + timedelta(days=2)),
        "closed": (now - timedelta(days=2), now - timedelta(days=1)),
        "not_set": (None, None),
        "half_set": (now - timedelta(days=1), None),
    }[state]


@pytest.fixture
def ids(app, users, create_user):
    """An open-window exam assigned to the approved examiner, plus a second examiner."""
    other_examiner = create_user("other@example.com", role="examiner", name="Other Examiner", approval_status="approved")
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        start, end = window("open")
        course = Course(code="MAD1", name="Modern Application Development I")
        exam = Examination(
            course=course, name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50,
            slot_creation_start=start, slot_creation_end=end,
        )
        unassigned = Examination(
            course=course, name="Secret Exam", exam_type="Viva", duration_minutes=30, maximum_marks=50,
            slot_creation_start=start, slot_creation_end=end,
        )
        db.session.add_all([exam, unassigned])
        db.session.flush()
        db.session.add_all([
            ExaminerAssignment(examination=exam, examiner=examiner),
            ExaminerAssignment(examination_id=exam.id, examiner_id=other_examiner),
        ])
        db.session.commit()
        return {"exam": exam.id, "unassigned": unassigned.id, "examiner": examiner.id, "other": other_examiner}


@pytest.fixture
def examiner_client(client, users, ids):
    login(client, users["examiner"])
    return client


def slots_page(exam_id):
    return f"/examiner/examinations/{exam_id}/slots"


def new_page(exam_id):
    return f"/examiner/examinations/{exam_id}/slots/new"


def slot_data(client, path, **fields):
    data = {
        "exam_date": FUTURE.isoformat(),
        "start_time": "10:00",
        "end_time": "10:30",
        "capacity": "3",
        "csrf_token": csrf_token(client, path),
    }
    data.update(fields)
    return data


def make_slot(app, exam_id, examiner_id, start=time(10, 0), end=time(10, 30), capacity=3, status="open", day=FUTURE):
    with app.app_context():
        slot = ExaminationSlot(
            examination_id=exam_id, examiner_id=examiner_id, exam_date=day,
            start_time=start, end_time=end, capacity=capacity, status=status,
        )
        db.session.add(slot)
        db.session.commit()
        return slot.id


def book(app, create_user, slot_id, email):
    student_id = create_user(email, role="student")
    with app.app_context():
        db.session.add(Booking(student_id=student_id, slot=db.session.get(ExaminationSlot, slot_id)))
        db.session.commit()


def set_window(app, exam_id, state):
    with app.app_context():
        exam = db.session.get(Examination, exam_id)
        exam.slot_creation_start, exam.slot_creation_end = window(state)
        db.session.commit()


def all_slots(app):
    with app.app_context():
        return ExaminationSlot.query.order_by(ExaminationSlot.id).all()


def get_slot(app, slot_id):
    with app.app_context():
        return db.session.get(ExaminationSlot, slot_id)


# Dashboard and listing


def test_dashboard_lists_assigned_exams_with_window_state(app, examiner_client, ids):
    html = examiner_client.get("/examiner/dashboard").get_data(as_text=True)

    assert "Your examinations (1)" in html
    assert "Viva 1" in html and "Open now" in html
    assert "Secret Exam" not in html


@pytest.mark.parametrize(
    "state, label", [("upcoming", "Not open yet"), ("closed", "Closed"), ("not_set", "Not set")]
)
def test_dashboard_shows_other_window_states(app, examiner_client, ids, state, label):
    set_window(app, ids["exam"], state)

    assert label in examiner_client.get("/examiner/dashboard").get_data(as_text=True)


def test_slot_list_shows_only_own_slots(app, examiner_client, ids):
    make_slot(app, ids["exam"], ids["examiner"], start=time(9, 0), end=time(9, 30))
    make_slot(app, ids["exam"], ids["other"], start=time(15, 0), end=time(15, 30))

    html = examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)

    assert "09:00–09:30" in html
    assert "15:00–15:30" not in html


# Creating


def test_examiner_can_create_slot(app, examiner_client, ids):
    path = new_page(ids["exam"])

    response = examiner_client.post(path, data=slot_data(examiner_client, path))

    assert response.status_code == 302
    assert response.headers["Location"] == slots_page(ids["exam"])
    [slot] = all_slots(app)
    assert (slot.examination_id, slot.examiner_id) == (ids["exam"], ids["examiner"])
    assert (slot.exam_date, slot.start_time, slot.end_time) == (FUTURE, time(10, 0), time(10, 30))
    assert (slot.capacity, slot.status) == (3, "open")
    assert "Slot created." in examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)


@pytest.fixture
def local_noon_today(monkeypatch):
    """Pin the app's clock to 12:00 IST today so same-day tests never depend on the real minute."""
    today = (utcnow() + IST).date()
    fixed_utc = datetime.combine(today, time(12, 0)) - IST
    monkeypatch.setattr("backend.controllers.utcnow", lambda: fixed_utc)
    return today


@pytest.mark.parametrize("start, end", [("12:00", "12:30"), ("12:30", "13:00")])
def test_slot_later_today_is_allowed(app, examiner_client, ids, local_noon_today, start, end):
    path = new_page(ids["exam"])

    response = examiner_client.post(
        path, data=slot_data(examiner_client, path, exam_date=local_noon_today.isoformat(), start_time=start, end_time=end)
    )

    assert response.status_code == 302
    assert all_slots(app)[0].exam_date == local_noon_today


def test_slot_earlier_today_is_rejected(app, examiner_client, ids, local_noon_today):
    path = new_page(ids["exam"])

    response = examiner_client.post(
        path, data=slot_data(examiner_client, path, exam_date=local_noon_today.isoformat(), start_time="11:59", end_time="12:30")
    )

    assert response.status_code == 200
    assert "For today, choose a start time that has not passed yet." in response.get_data(as_text=True)
    assert all_slots(app) == []


def test_earlier_time_on_future_date_is_allowed(app, examiner_client, ids, local_noon_today):
    path = new_page(ids["exam"])
    tomorrow = local_noon_today + timedelta(days=1)

    response = examiner_client.post(
        path, data=slot_data(examiner_client, path, exam_date=tomorrow.isoformat(), start_time="08:00", end_time="08:30")
    )

    assert response.status_code == 302


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"exam_date": ""}, "This field is required."),
        ({"exam_date": "31/12/2030"}, "Not a valid date value."),
        ({"exam_date": (date.today() - timedelta(days=2)).isoformat()}, "Choose today or a future date."),
        ({"start_time": ""}, "This field is required."),
        ({"end_time": "25:00"}, "Not a valid time value."),
        ({"start_time": "11:00", "end_time": "10:30"}, "End time must be after the start time."),
        ({"start_time": "10:00", "end_time": "10:00"}, "End time must be after the start time."),
        ({"end_time": "10:29"}, "at least 30 minutes long (the examination duration)."),
        ({"capacity": ""}, "This field is required."),
        ({"capacity": "0"}, "Number must be at least 1."),
        ({"capacity": "-3"}, "Number must be at least 1."),
        ({"capacity": "2.5"}, "Not a valid integer value."),
    ],
)
def test_invalid_slot_input_is_rejected(app, examiner_client, ids, fields, message):
    path = new_page(ids["exam"])

    response = examiner_client.post(path, data=slot_data(examiner_client, path, **fields))

    assert response.status_code == 200
    assert message in response.get_data(as_text=True)
    assert all_slots(app) == []


@pytest.mark.parametrize(
    "start, end",
    [("10:00", "10:30"), ("10:15", "10:45"), ("09:45", "10:15"), ("09:00", "11:00")],
)
def test_overlapping_slot_is_rejected(app, examiner_client, ids, start, end):
    make_slot(app, ids["exam"], ids["examiner"])  # 10:00-10:30
    path = new_page(ids["exam"])

    response = examiner_client.post(path, data=slot_data(examiner_client, path, start_time=start, end_time=end))

    assert response.status_code == 200
    assert "Overlaps your 10:00-10:30 slot for Viva 1 on this date." in response.get_data(as_text=True)
    assert len(all_slots(app)) == 1


def test_overlap_check_covers_examiners_other_exams(app, examiner_client, ids):
    with app.app_context():
        start, end = window("open")
        other_exam = Examination(
            course_id=db.session.get(Examination, ids["exam"]).course_id, name="Practical", exam_type="Lab",
            duration_minutes=30, maximum_marks=20, slot_creation_start=start, slot_creation_end=end,
        )
        db.session.add(other_exam)
        db.session.flush()
        db.session.add(ExaminerAssignment(examination_id=other_exam.id, examiner_id=ids["examiner"]))
        db.session.commit()
        other_exam_id = other_exam.id
    make_slot(app, other_exam_id, ids["examiner"])
    path = new_page(ids["exam"])

    response = examiner_client.post(path, data=slot_data(examiner_client, path, start_time="10:10", end_time="10:40"))

    assert "Overlaps your 10:00-10:30 slot for Practical on this date." in response.get_data(as_text=True)


@pytest.mark.parametrize(
    "fields",
    [
        {"start_time": "10:30", "end_time": "11:00"},  # starts exactly when the other ends
        {"start_time": "09:30", "end_time": "10:00"},  # ends exactly when the other starts
        {"exam_date": (FUTURE + timedelta(days=1)).isoformat()},  # same times, different day
    ],
)
def test_non_overlapping_slots_are_allowed(app, examiner_client, ids, fields):
    make_slot(app, ids["exam"], ids["examiner"])
    path = new_page(ids["exam"])

    response = examiner_client.post(path, data=slot_data(examiner_client, path, **fields))

    assert response.status_code == 302
    assert len(all_slots(app)) == 2


def test_cancelled_slot_does_not_block_new_slot(app, examiner_client, ids):
    make_slot(app, ids["exam"], ids["examiner"], status="cancelled")
    path = new_page(ids["exam"])

    assert examiner_client.post(path, data=slot_data(examiner_client, path)).status_code == 302
    assert len(all_slots(app)) == 2


def test_other_examiners_may_overlap(app, examiner_client, ids):
    make_slot(app, ids["exam"], ids["other"])
    path = new_page(ids["exam"])

    assert examiner_client.post(path, data=slot_data(examiner_client, path)).status_code == 302
    assert len(all_slots(app)) == 2


# Slot-creation window


@pytest.mark.parametrize(
    "state, message",
    [
        ("upcoming", "Slot creation opens on"),
        ("closed", "Slot creation closed on"),
        ("not_set", "has not set a slot-creation window"),
        ("half_set", "has not set a slot-creation window"),
    ],
)
def test_creation_requires_open_window(app, examiner_client, ids, state, message):
    set_window(app, ids["exam"], state)
    path = new_page(ids["exam"])
    token = csrf_token(examiner_client, slots_page(ids["exam"]))

    assert examiner_client.get(path).status_code == 302
    response = examiner_client.post(path, data=slot_data(examiner_client, slots_page(ids["exam"]), csrf_token=token))

    assert response.status_code == 302
    assert all_slots(app) == []
    html = examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)
    assert message in html
    assert "Add slot" not in html


def test_window_ignores_examination_status(app, examiner_client, ids):
    with app.app_context():
        db.session.get(Examination, ids["exam"]).status = "draft"
        db.session.commit()
    path = new_page(ids["exam"])

    assert examiner_client.post(path, data=slot_data(examiner_client, path)).status_code == 302


# Editing


def test_examiner_can_edit_own_slot_without_self_overlap(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    path = f"/examiner/slots/{slot_id}/edit"
    assert 'value="10:00"' in examiner_client.get(path).get_data(as_text=True)

    response = examiner_client.post(path, data=slot_data(examiner_client, path, end_time="10:45", capacity="5"))

    assert response.status_code == 302
    slot = get_slot(app, slot_id)
    assert (slot.end_time, slot.capacity) == (time(10, 45), 5)


def test_edit_cannot_overlap_another_slot(app, examiner_client, ids):
    make_slot(app, ids["exam"], ids["examiner"])
    slot_id = make_slot(app, ids["exam"], ids["examiner"], start=time(11, 0), end=time(11, 30))
    path = f"/examiner/slots/{slot_id}/edit"

    response = examiner_client.post(path, data=slot_data(examiner_client, path, start_time="10:15", end_time="10:45"))

    assert response.status_code == 200
    assert "Overlaps your 10:00-10:30 slot" in response.get_data(as_text=True)
    assert get_slot(app, slot_id).start_time == time(11, 0)


@pytest.mark.parametrize("state", ["closed", "upcoming", "not_set"])
def test_edit_requires_open_window(app, examiner_client, ids, state):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    path = f"/examiner/slots/{slot_id}/edit"
    token = csrf_token(examiner_client, slots_page(ids["exam"]))
    set_window(app, ids["exam"], state)

    assert examiner_client.get(path).status_code == 302
    examiner_client.post(path, data=slot_data(examiner_client, slots_page(ids["exam"]), capacity="9", csrf_token=token))

    assert get_slot(app, slot_id).capacity == 3


def test_cancelled_slot_cannot_be_edited(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["examiner"], status="cancelled")
    path = f"/examiner/slots/{slot_id}/edit"

    assert examiner_client.get(path).status_code == 302
    assert "Cancelled slots cannot be edited." in examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)


def test_capacity_cannot_drop_below_active_bookings(app, examiner_client, ids, create_user):
    slot_id = make_slot(app, ids["exam"], ids["examiner"], capacity=3)
    book(app, create_user, slot_id, "s1@example.com")
    book(app, create_user, slot_id, "s2@example.com")
    path = f"/examiner/slots/{slot_id}/edit"

    response = examiner_client.post(path, data=slot_data(examiner_client, path, capacity="1"))

    assert response.status_code == 200
    assert "2 student(s) already booked; capacity cannot be lower than that." in response.get_data(as_text=True)
    assert get_slot(app, slot_id).capacity == 3

    response = examiner_client.post(path, data=slot_data(examiner_client, path, capacity="2"))
    assert response.status_code == 302
    assert get_slot(app, slot_id).capacity == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"exam_date": (FUTURE + timedelta(days=1)).isoformat()},
        {"start_time": "10:05", "end_time": "10:35"},
        {"end_time": "10:45"},
    ],
)
def test_booked_slot_date_and_times_cannot_change(app, examiner_client, ids, create_user, fields):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    book(app, create_user, slot_id, "s1@example.com")
    path = f"/examiner/slots/{slot_id}/edit"

    response = examiner_client.post(path, data=slot_data(examiner_client, path, **fields))

    assert response.status_code == 200
    assert "the date and times cannot be changed. Only capacity can be edited." in response.get_data(as_text=True)
    slot = get_slot(app, slot_id)
    assert (slot.exam_date, slot.start_time, slot.end_time) == (FUTURE, time(10, 0), time(10, 30))
    with app.app_context():
        assert Booking.query.one().status == "booked"


def test_booked_slot_capacity_can_still_change(app, examiner_client, ids, create_user):
    slot_id = make_slot(app, ids["exam"], ids["examiner"], capacity=3)
    book(app, create_user, slot_id, "s1@example.com")
    path = f"/examiner/slots/{slot_id}/edit"

    response = examiner_client.post(path, data=slot_data(examiner_client, path, capacity="6"))

    assert response.status_code == 302
    assert get_slot(app, slot_id).capacity == 6


def test_slot_with_only_cancelled_bookings_can_move(app, examiner_client, ids, create_user):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    book(app, create_user, slot_id, "s1@example.com")
    with app.app_context():
        Booking.query.one().cancel()
        db.session.commit()
    path = f"/examiner/slots/{slot_id}/edit"

    response = examiner_client.post(path, data=slot_data(examiner_client, path, start_time="14:00", end_time="14:30"))

    assert response.status_code == 302
    assert get_slot(app, slot_id).start_time == time(14, 0)


def test_cancelled_bookings_do_not_limit_capacity(app, examiner_client, ids, create_user):
    slot_id = make_slot(app, ids["exam"], ids["examiner"], capacity=3)
    book(app, create_user, slot_id, "s1@example.com")
    with app.app_context():
        Booking.query.one().cancel()
        db.session.commit()
    path = f"/examiner/slots/{slot_id}/edit"

    assert examiner_client.post(path, data=slot_data(examiner_client, path, capacity="1")).status_code == 302


# Cancelling


def cancel(client, slot_id, token="from-page", page="/examiner/dashboard"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, page)
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/examiner/slots/{slot_id}/cancel", data=data)


def test_examiner_can_cancel_slot_without_bookings(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])

    response = cancel(examiner_client, slot_id)

    assert response.status_code == 302
    assert get_slot(app, slot_id).status == "cancelled"
    assert len(all_slots(app)) == 1  # kept as history


@pytest.mark.parametrize("state", ["closed", "not_set"])
def test_cancellation_is_allowed_outside_window(app, examiner_client, ids, state):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    set_window(app, ids["exam"], state)

    cancel(examiner_client, slot_id)

    assert get_slot(app, slot_id).status == "cancelled"


def test_slot_with_active_bookings_cannot_be_cancelled(app, examiner_client, ids, create_user):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    book(app, create_user, slot_id, "s1@example.com")

    response = cancel(examiner_client, slot_id)

    assert response.status_code == 302
    assert get_slot(app, slot_id).status == "open"
    with app.app_context():
        assert Booking.query.one().status == "booked"
    html = examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)
    assert "has 1 active booking(s), so it cannot be cancelled" in html
    assert "Has bookings" in html


def test_cancelling_twice_is_safe(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    cancel(examiner_client, slot_id)

    assert cancel(examiner_client, slot_id).status_code == 302
    assert "already cancelled" in examiner_client.get(slots_page(ids["exam"])).get_data(as_text=True)


# Ownership and assignment


def test_unassigned_examination_returns_404(app, examiner_client, ids):
    exam_id = ids["unassigned"]
    assert examiner_client.get(slots_page(exam_id)).status_code == 404
    assert examiner_client.get(new_page(exam_id)).status_code == 404
    path = new_page(ids["exam"])
    assert examiner_client.post(new_page(exam_id), data=slot_data(examiner_client, path)).status_code == 404
    assert examiner_client.get(slots_page(99999)).status_code == 404
    assert all_slots(app) == []


def test_other_examiners_slots_return_404(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["other"])
    path = f"/examiner/slots/{slot_id}/edit"

    assert examiner_client.get(path).status_code == 404
    assert examiner_client.post(path, data=slot_data(examiner_client, slots_page(ids["exam"]), capacity="9")).status_code == 404
    assert cancel(examiner_client, slot_id).status_code == 404
    slot = get_slot(app, slot_id)
    assert (slot.capacity, slot.status) == (3, "open")


def test_nonexistent_slot_returns_404(examiner_client):
    assert examiner_client.get("/examiner/slots/99999/edit").status_code == 404
    assert cancel(examiner_client, 99999).status_code == 404


# Roles, approval and login


SLOT_ROUTES = ["/examiner/examinations/{exam}/slots", "/examiner/examinations/{exam}/slots/new", "/examiner/slots/{slot}/edit"]


@pytest.mark.parametrize("route", SLOT_ROUTES)
def test_logged_out_users_are_redirected(app, client, ids, route):
    path = route.format(exam=ids["exam"], slot=make_slot(app, ids["exam"], ids["examiner"]))

    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


@pytest.mark.parametrize("role", ["admin", "student"])
def test_other_roles_are_forbidden(app, client, users, ids, role):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    login(client, users[role])

    for route in SLOT_ROUTES:
        assert client.get(route.format(exam=ids["exam"], slot=slot_id)).status_code == 403
    path = new_page(ids["exam"])
    token = csrf_token(client, f"/{role}/dashboard")
    assert client.post(path, data=slot_data(client, f"/{role}/dashboard", csrf_token=token)).status_code == 403
    assert cancel(client, slot_id, token=token).status_code == 403
    assert get_slot(app, slot_id).status == "open"
    assert len(all_slots(app)) == 1


@pytest.mark.parametrize(
    "change",
    [{"approval_status": "pending"}, {"approval_status": "rejected"}, {"is_active": False}],
)
def test_examiner_who_loses_approval_or_activation_is_locked_out(app, examiner_client, ids, change):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    token = csrf_token(examiner_client, slots_page(ids["exam"]))
    with app.app_context():
        user = db.session.get(User, ids["examiner"])
        for key, value in change.items():
            setattr(user, key, value)
        db.session.commit()

    response = examiner_client.get(slots_page(ids["exam"]))
    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")
    cancel(examiner_client, slot_id, token=token)
    assert get_slot(app, slot_id).status == "open"


def test_pending_examiner_cannot_log_in_to_manage_slots(app, client, create_user):
    create_user("new@example.com", role="examiner")

    login(client, "new@example.com")

    assert client.get("/examiner/dashboard").status_code == 302


# CSRF and methods


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_create_requires_valid_csrf_token(app, examiner_client, ids, token):
    path = new_page(ids["exam"])
    data = slot_data(examiner_client, path)
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert examiner_client.post(path, data=data).status_code == 400
    assert all_slots(app) == []


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_edit_and_cancel_require_valid_csrf_token(app, examiner_client, ids, token):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])
    path = f"/examiner/slots/{slot_id}/edit"
    data = slot_data(examiner_client, path, capacity="9")
    data.pop("csrf_token")
    if token:
        data["csrf_token"] = token

    assert examiner_client.post(path, data=data).status_code == 400
    assert cancel(examiner_client, slot_id, token=token).status_code == 400
    slot = get_slot(app, slot_id)
    assert (slot.capacity, slot.status) == (3, "open")


def test_get_requests_do_not_change_slots(app, examiner_client, ids):
    slot_id = make_slot(app, ids["exam"], ids["examiner"])

    assert examiner_client.get(f"/examiner/slots/{slot_id}/cancel").status_code == 405
    examiner_client.get(f"{new_page(ids['exam'])}?exam_date={FUTURE}&start_time=12:00&end_time=12:30&capacity=1")
    examiner_client.get(f"/examiner/slots/{slot_id}/edit?capacity=9")

    assert len(all_slots(app)) == 1
    slot = get_slot(app, slot_id)
    assert (slot.capacity, slot.status) == (3, "open")
