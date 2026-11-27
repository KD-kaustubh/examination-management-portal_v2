"""Admin interventions: reschedule bookings and slots, reassign examiners, publish results."""

from datetime import timedelta

from backend.models import Booking, Evaluation, ExaminationSlot, db


def test_reschedule_booking_to_another_examiner(app, client, admin_h, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 4, "10:00", 1)])
    booking_id = book(ids["slots"][0])
    options = client.get(f"/api/admin/bookings/{booking_id}", headers=admin_h).get_json()["reschedule_options"]
    assert [s["id"] for s in options] == [ids["slots"][1]]

    response = client.post(f"/api/admin/bookings/{booking_id}/reschedule", headers=admin_h, json={"slot_id": ids["slots"][1]})
    assert response.status_code == 200
    assert response.get_json()["booking"]["slot"]["examiner"]["email"] == "examiner2@example.com"
    with app.app_context():
        booking = db.session.get(Booking, booking_id)
        assert booking.rescheduled_from_slot_id == ids["slots"][0]
        assert db.session.get(ExaminationSlot, ids["slots"][0]).status == "available"
        assert db.session.get(ExaminationSlot, ids["slots"][1]).status == "full"
    assert any(m["Subject"].startswith("Booking rescheduled") for m in outbox)


def test_reschedule_works_after_booking_closes(client, admin_h, setup_exam, book):
    # Exceptional situations: the Admin is not bound by the booking window.
    ids = setup_exam(status="closed", slots=[("examiner", 3, "10:00", 2), ("examiner2", 3, "12:00", 2)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/admin/bookings/{booking_id}/reschedule", headers=admin_h, json={"slot_id": ids["slots"][1]})
    assert response.status_code == 200


def test_reschedule_rules(app, client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 3, "12:00", 1)])
    other = setup_exam(slots=[("examiner", 5, "10:00", 1)])
    booking_id = book(ids["slots"][0])
    book(ids["slots"][1], student_key="student2")
    url = f"/api/admin/bookings/{booking_id}/reschedule"
    assert client.post(url, headers=admin_h, json={"slot_id": ids["slots"][1]}).get_json()["error"] == "This slot is full."
    assert "same examination" in client.post(url, headers=admin_h, json={"slot_id": other["slots"][0]}).get_json()["error"]

    with app.app_context():
        db.session.add(Evaluation(booking_id=booking_id))
        db.session.commit()
    assert "evaluation has already started" in client.post(url, headers=admin_h, json={"slot_id": ids["slots"][1]}).get_json()["error"]


def test_reassign_slot_to_another_examiner(app, client, admin_h, examiner2_h, users, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    slot_id = ids["slots"][0]
    response = client.post(f"/api/admin/slots/{slot_id}/reassign", headers=admin_h, json={"examiner_id": users["examiner2"]})
    assert response.status_code == 200
    students = client.get(f"/api/examiner/examinations/{ids['exam']}/students", headers=examiner2_h).get_json()["bookings"]
    assert len(students) == 1
    assert any(m["Subject"].startswith("Slot updated") for m in outbox)


def test_reassign_rules(client, admin_h, users, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2), ("examiner2", 3, "10:15", 2)])
    url = f"/api/admin/slots/{ids['slots'][0]}/reassign"
    # examiner2 already has an overlapping slot
    assert "Overlaps" in client.post(url, headers=admin_h, json={"examiner_id": users["examiner2"]}).get_json()["errors"]["examiner_id"]
    assert client.post(url, headers=admin_h, json={"examiner_id": users["student"]}).status_code == 400
    assert client.post(url, headers=admin_h, json={"examiner_id": users["examiner"]}).status_code == 400


def test_admin_can_move_a_booked_slot(client, admin_h, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    slot = client.get(f"/api/admin/slots/{ids['slots'][0]}", headers=admin_h).get_json()["slot"]
    from datetime import date

    new_date = (date.fromisoformat(slot["exam_date"]) + timedelta(days=1)).isoformat()
    response = client.put(f"/api/admin/slots/{slot['id']}", headers=admin_h,
                          json={"exam_date": new_date, "start_time": "14:00", "end_time": "14:30", "capacity": 2})
    assert response.status_code == 200
    assert response.get_json()["slot"]["start_time"] == "14:00"
    assert any(m["Subject"].startswith("Slot updated") for m in outbox)

    too_small = client.put(f"/api/admin/slots/{slot['id']}", headers=admin_h,
                           json={"exam_date": new_date, "start_time": "14:00", "end_time": "14:30", "capacity": 0})
    assert too_small.status_code == 400


def test_admin_lists_and_filters_slots_and_bookings(client, admin_h, users, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2), ("examiner2", 3, "12:00", 2)])
    book(ids["slots"][0])
    slots = client.get(f"/api/admin/slots?examiner_id={users['examiner2']}", headers=admin_h).get_json()["slots"]
    assert [s["id"] for s in slots] == [ids["slots"][1]]
    bookings = client.get("/api/admin/bookings?q=Exa", headers=admin_h).get_json()["bookings"]
    assert len(bookings) == 1
    assert client.get("/api/admin/bookings?status=cancelled", headers=admin_h).get_json()["bookings"] == []


def test_publication_rules(client, admin_h, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    url = f"/api/admin/examinations/{ids['exam']}/publish"
    blocked = client.post(url, headers=admin_h)
    assert blocked.status_code == 409
    assert "1 booking(s) still need" in blocked.get_json()["error"]

    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 5, str(communication): 5}, "submit": True})
    progress = client.get(f"/api/admin/examinations/{ids['exam']}/results", headers=admin_h).get_json()
    assert progress["counts"]["submitted"] == 1 and progress["block_reason"] is None

    response = client.post(url, headers=admin_h)
    assert response.get_json()["examination"]["status"] == "completed"
    assert client.post(url, headers=admin_h).status_code == 409  # already published


def test_cannot_publish_while_booking_open(client, admin_h, setup_exam):
    ids = setup_exam(status="booking_open")
    response = client.post(f"/api/admin/examinations/{ids['exam']}/publish", headers=admin_h)
    assert "Close booking" in response.get_json()["error"]


def test_reschedule_refused_once_slot_started(client, admin_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2), ("examiner2", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/admin/bookings/{booking_id}/reschedule", headers=admin_h, json={"slot_id": ids["slots"][1]})
    assert "already started" in response.get_json()["error"]


def test_reassign_refused_with_draft_evaluation(app, client, admin_h, users, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    with app.app_context():
        db.session.add(Evaluation(booking_id=booking_id))
        db.session.commit()
    response = client.post(f"/api/admin/slots/{ids['slots'][0]}/reassign", headers=admin_h,
                           json={"examiner_id": users["examiner2"]})
    assert response.status_code == 409
    assert "Evaluation has started" in response.get_json()["error"]


def test_result_statistics(client, admin_h, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2)], maximum_marks=50)
    concepts, communication = ids["criteria"]
    bookings = [book(ids["slots"][0], "student"), book(ids["slots"][0], "student2")]
    url = f"/api/admin/examinations/{ids['exam']}/results"
    assert client.get(url, headers=admin_h).get_json()["stats"]["evaluated"] == 0

    # 10/10*60% + 5/5*40% of 50 = 50, and the other student is absent.
    client.put(f"/api/examiner/bookings/{bookings[0]}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 10, str(communication): 5}, "submit": True})
    client.post(f"/api/examiner/bookings/{bookings[1]}/absent", headers=examiner_h, json={})
    stats = client.get(url, headers=admin_h).get_json()["stats"]
    assert stats == {"evaluated": 2, "absent": 1, "average": 50, "highest": 50, "lowest": 50, "average_percent": 100.0}


def test_admin_cancel_emails_the_student(client, admin_h, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/admin/bookings/{booking_id}/cancel", headers=admin_h)
    assert response.get_json()["booking"]["status"] == "cancelled"
    assert any(m["Subject"].startswith("Booking cancelled") for m in outbox)


def test_admin_actions_are_logged(client, admin_h, users, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 4, "10:00", 1)])
    booking_id = book(ids["slots"][0])
    client.post(f"/api/admin/bookings/{booking_id}/reschedule", headers=admin_h, json={"slot_id": ids["slots"][1]})
    client.patch(f"/api/admin/examinations/{ids['exam']}/status", headers=admin_h, json={"status": "closed"})

    data = client.get("/api/admin/audit", headers=admin_h).get_json()
    log = data["entries"]
    assert [e["action"] for e in log] == ["change status", "reschedule booking"]  # newest first; GETs are not logged
    assert log[0]["actor"]["name"] == "Admin" and "Closed" in log[0]["details"]
    assert set(data["actions"]) == {"change status", "reschedule booking"}
    only = client.get("/api/admin/audit?action=reschedule booking", headers=admin_h).get_json()["entries"]
    assert len(only) == 1 and "Second Examiner" in only[0]["details"]
    assert client.get("/api/admin/audit?q=nothing-like-this", headers=admin_h).get_json()["entries"] == []


def test_audit_log_is_admin_only(client, examiner_h):
    assert client.get("/api/admin/audit", headers=examiner_h).status_code == 403
