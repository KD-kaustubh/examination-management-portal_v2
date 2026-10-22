"""Student examination discovery and booking.

The app's clock is pinned to 12:00 IST on 10 Jan 2030 (06:30 UTC), so every
window and "has this slot started?" check is deterministic.
"""

from datetime import date, datetime, time, timedelta
from urllib.parse import quote

import pytest
from helpers import csrf_token, login
from sqlalchemy.exc import OperationalError

from backend.models import Booking, Course, Examination, ExaminationSlot, User, db

FIXED_UTC = datetime(2030, 1, 10, 6, 30)  # 12:00 IST
TODAY = date(2030, 1, 10)
FUTURE = date(2030, 1, 15)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr("backend.controllers.utcnow", lambda: FIXED_UTC)


@pytest.fixture
def world(app, users):
    """An exam with an open booking window and a range of slots; returns ids."""
    with app.app_context():
        examiner = User.query.filter_by(email=users["examiner"]).one()
        exam = Examination(
            course=Course(code="MAD1", name="Modern Application Development I"),
            name="Viva 1", exam_type="Viva", duration_minutes=30, maximum_marks=50,
            booking_start=datetime(2030, 1, 1), booking_end=datetime(2030, 1, 20),
        )
        db.session.add(exam)
        db.session.flush()

        def slot(day, start, capacity=2, status="open"):
            end = (datetime.combine(day, start) + timedelta(minutes=30)).time()
            s = ExaminationSlot(
                examination_id=exam.id, examiner_id=examiner.id, exam_date=day,
                start_time=start, end_time=end, capacity=capacity, status=status,
            )
            db.session.add(s)
            return s

        slots = {
            "future": slot(FUTURE, time(10, 0)),
            "future2": slot(date(2030, 1, 16), time(10, 0)),
            "later_today": slot(TODAY, time(12, 30)),
            "started": slot(TODAY, time(11, 0)),
            "cancelled": slot(date(2030, 1, 17), time(10, 0), status="cancelled"),
            "single": slot(date(2030, 1, 18), time(10, 0), capacity=1),
        }
        db.session.commit()
        ids = {name: s.id for name, s in slots.items()}
        ids["exam"] = exam.id
        ids["course"] = exam.course_id
        ids["student"] = User.query.filter_by(email=users["student"]).one().id
        return ids


@pytest.fixture
def student_client(client, users, world):
    login(client, users["student"])
    return client


def book(client, slot_id, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, "/student/dashboard")
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/student/slots/{slot_id}/book", data=data)


def add_booking(app, student_id, slot_id, status="booked"):
    with app.app_context():
        booking = Booking(student_id=student_id, slot=db.session.get(ExaminationSlot, slot_id))
        db.session.add(booking)
        if status == "cancelled":
            booking.cancel()
        elif status != "booked":
            booking.status = status
        db.session.commit()
        return booking.id


def bookings_for(app, slot_id=None, student_id=None):
    with app.app_context():
        query = Booking.query
        if slot_id is not None:
            query = query.filter_by(slot_id=slot_id)
        if student_id is not None:
            query = query.filter_by(student_id=student_id)
        return query.order_by(Booking.id).all()


def seats(app, slot_id):
    with app.app_context():
        return db.session.get(ExaminationSlot, slot_id).available_seats()


def update_exam(app, exam_id, **fields):
    with app.app_context():
        exam = db.session.get(Examination, exam_id)
        for key, value in fields.items():
            setattr(exam, key, value)
        db.session.commit()


def flashes(client):
    return client.get("/student/bookings").get_data(as_text=True)


# Discovery


def test_student_sees_examinations_with_open_booking_window(app, student_client, world):
    html = student_client.get("/student/examinations").get_data(as_text=True)

    assert "Examinations open for booking (1)" in html
    assert "MAD1" in html and "Viva 1" in html


@pytest.mark.parametrize(
    "fields",
    [
        {"booking_start": None, "booking_end": None},
        {"booking_start": datetime(2030, 1, 11), "booking_end": datetime(2030, 1, 20)},
        {"booking_start": datetime(2030, 1, 1), "booking_end": datetime(2030, 1, 10, 6, 0)},
    ],
    ids=["not_set", "upcoming", "closed"],
)
def test_examinations_outside_booking_window_are_hidden(app, student_client, world, fields):
    update_exam(app, world["exam"], **fields)

    html = student_client.get("/student/examinations").get_data(as_text=True)

    assert "Examinations open for booking (0)" in html
    assert student_client.get(f"/student/examinations/{world['exam']}").status_code == 404


def test_archived_course_is_hidden(app, student_client, world):
    with app.app_context():
        db.session.get(Course, world["course"]).status = "archived"
        db.session.commit()

    assert "Viva 1" not in student_client.get("/student/examinations").get_data(as_text=True)
    assert student_client.get(f"/student/examinations/{world['exam']}").status_code == 404


def test_booking_ignores_examination_status(app, student_client, world):
    update_exam(app, world["exam"], status="draft")

    assert "Viva 1" in student_client.get("/student/examinations").get_data(as_text=True)
    assert book(student_client, world["future"]).status_code == 302
    assert len(bookings_for(app, world["future"])) == 1


def test_exam_page_lists_only_open_unstarted_slots(app, student_client, world):
    html = student_client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)

    assert "15 Jan 2030" in html and "16 Jan 2030" in html
    assert "12:30–13:00" in html  # later today
    assert "11:00–11:30" not in html  # already started
    assert "17 Jan 2030" not in html  # cancelled slot
    assert "2 of 2" in html


def test_nonexistent_examination_returns_404(student_client):
    assert student_client.get("/student/examinations/99999").status_code == 404


# Booking


def test_student_can_book_slot_and_seats_update(app, student_client, world):
    response = book(student_client, world["future"])

    assert response.status_code == 302
    assert response.headers["Location"] == "/student/bookings"
    [booking] = bookings_for(app, world["future"])
    assert (booking.student_id, booking.examination_id, booking.status) == (world["student"], world["exam"], "booked")
    assert booking.cancelled_at is None
    assert seats(app, world["future"]) == 1
    assert "Booked Viva 1 on 15 Jan 2030 at 10:00." in flashes(student_client)


def test_slot_later_today_can_be_booked(app, student_client, world):
    assert book(student_client, world["later_today"]).status_code == 302
    assert len(bookings_for(app, world["later_today"])) == 1


def test_started_slot_cannot_be_booked(app, student_client, world):
    book(student_client, world["started"])

    assert bookings_for(app, world["started"]) == []
    assert "This slot has already started" in student_client.get(
        f"/student/examinations/{world['exam']}"
    ).get_data(as_text=True)


def test_cancelled_slot_cannot_be_booked(app, student_client, world):
    book(student_client, world["cancelled"])

    assert bookings_for(app, world["cancelled"]) == []
    assert "This slot is no longer available." in student_client.get(
        f"/student/examinations/{world['exam']}"
    ).get_data(as_text=True)


def test_full_slot_cannot_be_booked(app, student_client, world, create_user):
    other = create_user("other.student@example.com")
    add_booking(app, other, world["single"])

    response = book(student_client, world["single"])

    assert response.status_code == 302
    assert [b.student_id for b in bookings_for(app, world["single"])] == [other]
    html = student_client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)
    assert "This slot is full." in html
    assert "Full" in html


def test_cancelled_booking_frees_a_seat(app, student_client, world, create_user):
    other = create_user("other.student@example.com")
    add_booking(app, other, world["single"], status="cancelled")

    assert seats(app, world["single"]) == 1
    book(student_client, world["single"])
    assert len(bookings_for(app, world["single"], world["student"])) == 1


def test_second_booking_for_same_exam_is_rejected(app, student_client, world):
    book(student_client, world["future"])

    response = book(student_client, world["future2"])

    assert response.status_code == 302
    assert bookings_for(app, world["future2"]) == []
    html = student_client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)
    assert "You already have a booking for this examination." in html
    assert "Your slot" in html


def test_repeated_post_for_same_slot_is_safe(app, student_client, world):
    book(student_client, world["future"])

    response = book(student_client, world["future"])

    assert response.status_code == 302
    assert len(bookings_for(app, world["future"])) == 1
    assert "You have already booked this slot." in student_client.get(
        f"/student/examinations/{world['exam']}"
    ).get_data(as_text=True)


def test_rebooking_after_cancellation_is_allowed(app, student_client, world):
    add_booking(app, world["student"], world["future"], status="cancelled")

    assert book(student_client, world["future2"]).status_code == 302
    assert [b.status for b in bookings_for(app, student_id=world["student"])] == ["cancelled", "booked"]


def test_completed_booking_still_blocks_another_booking(app, student_client, world):
    add_booking(app, world["student"], world["future"], status="completed")

    book(student_client, world["future2"])

    assert bookings_for(app, world["future2"]) == []


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"booking_start": None, "booking_end": None}, "Booking is not open for this examination."),
        ({"booking_start": datetime(2030, 1, 11), "booking_end": datetime(2030, 1, 20)}, "Booking opens on 11 Jan 2030, 05:30."),
        ({"booking_start": datetime(2030, 1, 1), "booking_end": datetime(2030, 1, 10, 6, 0)}, "Booking closed on 10 Jan 2030, 11:30."),
    ],
    ids=["not_set", "upcoming", "closed"],
)
def test_booking_requires_open_window(app, student_client, world, fields, message):
    update_exam(app, world["exam"], **fields)

    response = book(student_client, world["future"])

    assert response.headers["Location"] == "/student/examinations"
    assert bookings_for(app, world["future"]) == []
    assert message in student_client.get("/student/examinations").get_data(as_text=True)


def test_booking_for_archived_course_is_rejected(app, student_client, world):
    with app.app_context():
        db.session.get(Course, world["course"]).status = "archived"
        db.session.commit()

    book(student_client, world["future"])

    assert bookings_for(app, world["future"]) == []
    assert "course has been archived" in student_client.get("/student/examinations").get_data(as_text=True)


def test_nonexistent_slot_returns_404(student_client):
    assert book(student_client, 99999).status_code == 404


# Safety nets


def test_capacity_recount_rolls_back_overbooking(app, student_client, world, create_user, monkeypatch):
    other = create_user("other.student@example.com")
    add_booking(app, other, world["single"])
    # Simulate a race: the pre-check sees a free seat that has just been taken.
    monkeypatch.setattr(ExaminationSlot, "available_seats", lambda self: 1)

    response = book(student_client, world["single"])

    assert response.status_code == 302
    assert [b.student_id for b in bookings_for(app, world["single"])] == [other]
    assert "This slot is full." in student_client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)


def test_unique_index_is_the_final_guard_against_duplicates(app, student_client, world, monkeypatch):
    add_booking(app, world["student"], world["future"])
    # Simulate a race where the friendly duplicate check misses the first booking.
    monkeypatch.setattr("backend.controllers.active_booking_for", lambda exam_id: None)

    response = book(student_client, world["future2"])

    assert response.status_code == 302
    assert bookings_for(app, world["future2"]) == []
    assert "You already have a booking for this examination." in student_client.get(
        f"/student/examinations/{world['exam']}"
    ).get_data(as_text=True)


def test_database_busy_error_is_handled_without_details(app, student_client, world, monkeypatch):
    def locked(self):
        raise OperationalError("SELECT ...", {}, Exception("database is locked"))

    monkeypatch.setattr(ExaminationSlot, "available_seats", lambda self: 1)
    monkeypatch.setattr(ExaminationSlot, "active_booking_count", locked)

    response = book(student_client, world["future"])

    assert response.status_code == 302
    assert bookings_for(app, world["future"]) == []
    html = student_client.get(f"/student/examinations/{world['exam']}").get_data(as_text=True)
    assert "The portal is busy right now. Please try booking again." in html
    assert "database is locked" not in html


# My bookings and dashboard


def test_bookings_page_splits_upcoming_and_history(app, student_client, world, create_user):
    with app.app_context():
        other_exam = Examination(
            course_id=world["course"], name="Practical", exam_type="Lab", duration_minutes=30, maximum_marks=20,
            booking_start=datetime(2030, 1, 1), booking_end=datetime(2030, 1, 20),
        )
        db.session.add(other_exam)
        db.session.flush()
        started = db.session.get(ExaminationSlot, world["started"])
        past_slot = ExaminationSlot(
            examination_id=other_exam.id, examiner_id=started.examiner_id, exam_date=TODAY,
            start_time=time(9, 0), end_time=time(9, 30), capacity=1,
        )
        db.session.add(past_slot)
        db.session.commit()
        past_slot_id = past_slot.id
    add_booking(app, world["student"], world["future"], status="cancelled")
    add_booking(app, world["student"], world["future2"])
    add_booking(app, world["student"], past_slot_id)

    html = student_client.get("/student/bookings").get_data(as_text=True)
    upcoming, history = html.split("History (")

    assert "Upcoming (1)" in upcoming and "16 Jan 2030" in upcoming
    assert history.startswith("2)")
    assert "15 Jan 2030" in history and "Cancelled" in history
    assert "Practical" in history


def test_students_see_only_their_own_bookings(app, student_client, world, create_user):
    other = create_user("other.student@example.com", name="Somebody Else")
    add_booking(app, other, world["future2"])
    add_booking(app, world["student"], world["future"])

    html = student_client.get("/student/bookings").get_data(as_text=True)

    assert "15 Jan 2030" in html
    assert "16 Jan 2030" not in html


def test_dashboard_shows_open_exams_and_upcoming_bookings(app, student_client, world):
    html = student_client.get("/student/dashboard").get_data(as_text=True)
    assert "1 examination open for booking." in html
    assert "You have no upcoming bookings." in html

    book(student_client, world["future"])

    html = student_client.get("/student/dashboard").get_data(as_text=True)
    assert "Upcoming bookings (1)" in html
    assert "MAD1 Viva 1" in html and "15 Jan 2030 at 10:00" in html


# Access control


STUDENT_PAGES = ["/student/examinations", "/student/examinations/{exam}", "/student/bookings"]


@pytest.mark.parametrize("page", STUDENT_PAGES)
def test_logged_out_users_are_redirected(client, world, page):
    path = page.format(exam=world["exam"])

    response = client.get(path)

    assert response.status_code == 302
    assert response.headers["Location"] == f"/login?next={quote(path, safe='')}"


def test_logged_out_booking_is_redirected(app, client, world):
    response = client.post(f"/student/slots/{world['future']}/book", data={"csrf_token": csrf_token(client)})

    assert response.headers["Location"].startswith("/login")
    assert bookings_for(app, world["future"]) == []


@pytest.mark.parametrize("role", ["admin", "examiner"])
def test_other_roles_are_forbidden(app, client, users, world, role):
    login(client, users[role])

    for page in STUDENT_PAGES:
        assert client.get(page.format(exam=world["exam"])).status_code == 403
    token = csrf_token(client, f"/{role}/dashboard")
    assert book(client, world["future"], token=token).status_code == 403
    assert bookings_for(app, world["future"]) == []


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_unapproved_examiners_cannot_reach_student_pages(client, create_user, world, status):
    create_user("unapproved@example.com", role="examiner", approval_status=status)
    login(client, "unapproved@example.com")

    response = client.get("/student/examinations")

    assert response.status_code == 302
    assert response.headers["Location"].startswith("/login")


def test_deactivated_student_is_locked_out(app, student_client, world):
    token = csrf_token(student_client, "/student/dashboard")
    with app.app_context():
        db.session.get(User, world["student"]).is_active = False
        db.session.commit()

    assert student_client.get("/student/examinations").headers["Location"].startswith("/login")
    book(student_client, world["future"], token=token)
    assert bookings_for(app, world["future"]) == []


# CSRF and methods


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_booking_requires_valid_csrf_token(app, student_client, world, token):
    assert book(student_client, world["future"], token=token).status_code == 400
    assert bookings_for(app, world["future"]) == []


def test_get_cannot_book(app, student_client, world):
    assert student_client.get(f"/student/slots/{world['future']}/book").status_code == 405
    assert bookings_for(app, world["future"]) == []


def test_bookings_page_is_read_only(student_client):
    assert student_client.post("/student/bookings", data={"csrf_token": csrf_token(student_client, "/student/dashboard")}).status_code == 405


# Cancellation (Milestone 4B-2)


def cancel(client, booking_id, token="from-page"):
    data = {}
    if token == "from-page":
        data["csrf_token"] = csrf_token(client, "/student/dashboard")
    elif token is not None:
        data["csrf_token"] = token
    return client.post(f"/student/bookings/{booking_id}/cancel", data=data)


def get_booking(app, booking_id):
    with app.app_context():
        return db.session.get(Booking, booking_id)


def test_student_can_cancel_own_booking_and_history_is_kept(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"])

    response = cancel(student_client, booking_id)

    assert response.status_code == 302
    assert response.headers["Location"] == "/student/bookings"
    booking = get_booking(app, booking_id)
    assert booking.status == "cancelled"
    assert booking.cancelled_at is not None
    assert len(bookings_for(app, student_id=world["student"])) == 1  # row kept, not deleted
    html = student_client.get("/student/bookings").get_data(as_text=True)
    assert "Your booking for Viva 1 has been cancelled." in html
    assert "Upcoming (0)" in html and "History (1)" in html


def test_cancellation_releases_capacity_for_another_student(app, student_client, world, create_user):
    booking_id = add_booking(app, world["student"], world["single"])
    assert seats(app, world["single"]) == 0

    cancel(student_client, booking_id)

    assert seats(app, world["single"]) == 1
    create_user("next.student@example.com")
    other_client = app.test_client()
    login(other_client, "next.student@example.com")
    assert book(other_client, world["single"]).status_code == 302
    assert [b.status for b in bookings_for(app, world["single"])] == ["cancelled", "booked"]


def test_student_can_rebook_another_slot_after_cancelling(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"])
    cancel(student_client, booking_id)

    assert book(student_client, world["future2"]).status_code == 302
    assert [b.status for b in bookings_for(app, student_id=world["student"])] == ["cancelled", "booked"]


def test_repeated_cancellation_is_safe(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"])
    cancel(student_client, booking_id)
    first_cancelled_at = get_booking(app, booking_id).cancelled_at

    response = cancel(student_client, booking_id)

    assert response.status_code == 302
    booking = get_booking(app, booking_id)
    assert (booking.status, booking.cancelled_at) == ("cancelled", first_cancelled_at)
    assert "This booking is already cancelled." in student_client.get("/student/bookings").get_data(as_text=True)


def test_completed_booking_cannot_be_cancelled(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"], status="completed")

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "completed"
    assert "Completed bookings cannot be cancelled." in student_client.get("/student/bookings").get_data(as_text=True)


@pytest.mark.parametrize(
    "fields",
    [
        {"booking_start": None, "booking_end": None},
        {"booking_start": datetime(2030, 1, 1), "booking_end": datetime(2030, 1, 10, 6, 0)},
    ],
    ids=["not_set", "closed"],
)
def test_cancellation_requires_open_booking_window(app, student_client, world, fields):
    booking_id = add_booking(app, world["student"], world["future"])
    update_exam(app, world["exam"], **fields)

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "booked"
    html = student_client.get("/student/bookings").get_data(as_text=True)
    assert "Bookings can only be cancelled while the booking window is open." in html
    assert "Cancel booking" not in html


def test_cancellation_allowed_at_exact_window_close(app, student_client, world):
    # window_state() treats both ends as inclusive; cancellation must agree.
    booking_id = add_booking(app, world["student"], world["future"])
    update_exam(app, world["exam"], booking_end=FIXED_UTC)

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "cancelled"


def test_cancellation_rejected_once_slot_has_started(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["started"])

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "booked"
    assert "already started" in student_client.get("/student/bookings").get_data(as_text=True)


def test_cancellation_rejected_at_exact_slot_start(app, student_client, world, monkeypatch):
    booking_id = add_booking(app, world["student"], world["later_today"])  # starts 12:30 IST
    monkeypatch.setattr("backend.controllers.utcnow", lambda: datetime(2030, 1, 10, 7, 0))  # 12:30 IST

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "booked"


def test_cancellation_allowed_just_before_slot_start(app, student_client, world, monkeypatch):
    booking_id = add_booking(app, world["student"], world["later_today"])
    monkeypatch.setattr("backend.controllers.utcnow", lambda: datetime(2030, 1, 10, 6, 59))  # 12:29 IST

    cancel(student_client, booking_id)

    assert get_booking(app, booking_id).status == "cancelled"


def test_cancel_button_shown_only_when_allowed(app, student_client, world):
    add_booking(app, world["student"], world["future"])

    assert "Cancel booking" in student_client.get("/student/bookings").get_data(as_text=True)
    assert "Can be cancelled" in student_client.get("/student/dashboard").get_data(as_text=True)

    update_exam(app, world["exam"], booking_end=datetime(2030, 1, 10, 6, 0))
    html = student_client.get("/student/bookings").get_data(as_text=True)
    assert "Cancel booking" not in html
    assert "Cannot cancel now" in html


def test_other_students_booking_returns_404(app, student_client, world, create_user):
    other = create_user("other.student@example.com")
    booking_id = add_booking(app, other, world["future"])

    assert cancel(student_client, booking_id).status_code == 404
    assert get_booking(app, booking_id).status == "booked"


def test_unknown_booking_returns_404(student_client):
    assert cancel(student_client, 99999).status_code == 404


def test_logged_out_cancellation_is_redirected(app, client, world):
    booking_id = add_booking(app, world["student"], world["future"])

    response = client.post(f"/student/bookings/{booking_id}/cancel", data={"csrf_token": csrf_token(client)})

    assert response.headers["Location"].startswith("/login")
    assert get_booking(app, booking_id).status == "booked"


@pytest.mark.parametrize("role", ["admin", "examiner"])
def test_other_roles_cannot_cancel_bookings(app, client, users, world, role):
    booking_id = add_booking(app, world["student"], world["future"])
    login(client, users[role])

    assert cancel(client, booking_id, token=csrf_token(client, f"/{role}/dashboard")).status_code == 403
    assert get_booking(app, booking_id).status == "booked"


def test_deactivated_student_cannot_cancel(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"])
    token = csrf_token(student_client, "/student/dashboard")
    with app.app_context():
        db.session.get(User, world["student"]).is_active = False
        db.session.commit()

    response = cancel(student_client, booking_id, token=token)

    assert response.headers["Location"].startswith("/login")
    assert get_booking(app, booking_id).status == "booked"


@pytest.mark.parametrize("token", [None, "invalid-token"])
def test_cancellation_requires_valid_csrf_token(app, student_client, world, token):
    booking_id = add_booking(app, world["student"], world["future"])

    assert cancel(student_client, booking_id, token=token).status_code == 400
    assert get_booking(app, booking_id).status == "booked"


def test_get_cannot_cancel(app, student_client, world):
    booking_id = add_booking(app, world["student"], world["future"])

    assert student_client.get(f"/student/bookings/{booking_id}/cancel").status_code == 405
    assert get_booking(app, booking_id).status == "booked"
