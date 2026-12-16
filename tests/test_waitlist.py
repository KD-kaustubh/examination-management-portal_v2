"""Waitlist on full slots: join, leave, and automatic booking when a seat frees up."""

from sqlalchemy import event
from sqlalchemy.dialects import postgresql

from backend.models import Booking, WaitlistEntry, db


def join(client, headers, slot_id):
    return client.post(f"/api/student/slots/{slot_id}/waitlist", headers=headers)


def test_join_only_a_full_slot(client, student_h, student2_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    assert "not full" in join(client, student_h, ids["slots"][0]).get_json()["error"]
    book(ids["slots"][0], "student2")
    response = join(client, student_h, ids["slots"][0])
    assert response.status_code == 201 and response.get_json()["position"] == 1
    assert join(client, student_h, ids["slots"][0]).status_code == 409  # already waiting
    assert "already have a booking" in join(client, student2_h, ids["slots"][0]).get_json()["error"]

    slots = client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h).get_json()
    assert slots["my_waitlist"] == {str(ids["slots"][0]): 1}
    assert slots["slots"][0]["waitlist_count"] == 1


def test_leave_the_waitlist(client, student_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    book(ids["slots"][0], "student2")
    join(client, student_h, ids["slots"][0])
    assert client.delete(f"/api/student/slots/{ids['slots'][0]}/waitlist", headers=student_h).status_code == 200
    assert client.delete(f"/api/student/slots/{ids['slots'][0]}/waitlist", headers=student_h).status_code == 404


def test_cancellation_books_the_first_waiting_student(app, client, users, student_h, student2_h, setup_exam, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    booking = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student2_h).get_json()["booking"]
    join(client, student_h, ids["slots"][0])

    client.post(f"/api/student/bookings/{booking['id']}/cancel", headers=student2_h)
    with app.app_context():
        promoted = Booking.query.filter_by(student_id=users["student"], status="booked").one()
        assert promoted.slot_id == ids["slots"][0]
        assert WaitlistEntry.query.count() == 0
    assert any(m["Subject"].startswith("Booked from the waitlist") for m in outbox)


def test_booking_another_slot_removes_waitlist_entries(app, client, student_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 3, "12:00", 1)])
    book(ids["slots"][0], "student2")
    join(client, student_h, ids["slots"][0])
    assert client.post(f"/api/student/slots/{ids['slots'][1]}/book", headers=student_h).status_code == 201
    with app.app_context():
        assert WaitlistEntry.query.count() == 0


def test_no_automatic_booking_after_booking_closes(app, client, admin_h, users, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", 3, "10:00", 1)])
    booking_id = book(ids["slots"][0], "student2")
    with app.app_context():
        db.session.add(WaitlistEntry(slot_id=ids["slots"][0], student_id=users["student"]))
        db.session.commit()
    client.post(f"/api/admin/bookings/{booking_id}/cancel", headers=admin_h)
    with app.app_context():
        assert Booking.query.filter_by(student_id=users["student"]).count() == 0
        assert WaitlistEntry.query.count() == 1


def test_admin_capacity_increase_books_waiting_students(app, client, admin_h, users, student_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    book(ids["slots"][0], "student2")
    join(client, student_h, ids["slots"][0])
    slot = client.get(f"/api/admin/slots/{ids['slots'][0]}", headers=admin_h).get_json()["slot"]
    client.put(f"/api/admin/slots/{slot['id']}", headers=admin_h, json={
        "exam_date": slot["exam_date"], "start_time": slot["start_time"], "end_time": slot["end_time"], "capacity": 2,
    })
    with app.app_context():
        assert Booking.query.filter_by(student_id=users["student"], status="booked").count() == 1


def test_waitlist_listed_on_bookings_page(client, student_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    book(ids["slots"][0], "student2")
    join(client, student_h, ids["slots"][0])
    waitlist = client.get("/api/student/bookings", headers=student_h).get_json()["waitlist"]
    assert [(w["slot"]["id"], w["position"]) for w in waitlist] == [(ids["slots"][0], 1)]


def test_slots_are_locked_before_anything_is_written(app, client, admin_h, student_h, student2_h, setup_exam):
    # On Postgres, writing first or locking in different orders makes simultaneous requests
    # deadlock. SQLite has no row locks, so this checks which slots are locked, and when.
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 3, "12:00", 1)])
    first, second = ids["slots"]
    steps = []

    def record(conn, statement, *args):
        compiled = statement.compile(dialect=postgresql.dialect())
        if "FOR UPDATE" in str(compiled):
            steps.append(next(v for v in compiled.params.values() if isinstance(v, list)))
        elif str(compiled).startswith(("INSERT", "UPDATE", "DELETE")):
            steps.append("write")

    def steps_of(url, headers, method="post", **body):
        steps.clear()
        response = getattr(client, method)(url, json=body, headers=headers)
        assert response.status_code in (200, 201), response.get_json()
        return response.get_json(), [s for i, s in enumerate(steps) if i == 0 or s != "write"]

    with app.app_context():
        engine = db.engine
    event.listen(engine, "before_execute", record)
    try:
        data, locked = steps_of(f"/api/student/slots/{first}/book", student_h)
        assert locked == [[first]]
        booking = data["booking"]["id"]
        assert steps_of(f"/api/admin/bookings/{booking}/reschedule", admin_h, slot_id=second)[1] == [
            [first, second], [first, second]]  # the move, then filling the old slot from its waitlist
        assert steps_of(f"/api/student/slots/{second}/waitlist", student2_h)[1] == [[second]]
        assert steps_of(f"/api/student/bookings/{booking}/cancel", student_h)[1] == [
            [first, second], [first, second]]  # the cancellation, then the waitlist
        slot = client.get(f"/api/admin/slots/{first}", headers=admin_h).get_json()["slot"]
        changes = {key: slot[key] for key in ("exam_date", "start_time", "end_time")}
        assert steps_of(f"/api/admin/slots/{first}", admin_h, "put", capacity=2, **changes)[1] == [
            [first], [first, second]]  # the new capacity, then the waitlist
        assert steps_of(f"/api/admin/slots/{first}", admin_h, "delete")[1] == [[first]]
    finally:
        event.remove(engine, "before_execute", record)
    with app.app_context():
        assert Booking.query.filter_by(slot_id=second, status="booked").count() == 1
