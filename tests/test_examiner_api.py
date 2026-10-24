from datetime import datetime, timedelta, timezone

import pytest

from backend.models import Booking, Evaluation, ExaminationSlot, db


def local_today():
    # TestConfig uses the default IST offset (330 minutes).
    return (datetime.now(timezone.utc) + timedelta(minutes=330)).date()


def slot_payload(day_offset=3, start="10:00", end="10:30", capacity=2, **extra):
    payload = {
        "exam_date": (local_today() + timedelta(days=day_offset)).isoformat(),
        "start_time": start,
        "end_time": end,
        "capacity": capacity,
    }
    payload.update(extra)
    return payload


def test_create_slot_during_slot_creation(client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation")
    response = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h,
                           json=slot_payload(meeting_link="https://meet.example.com/abc"))
    assert response.status_code == 201
    slot = response.get_json()["slot"]
    assert slot["status"] == "available"
    assert slot["available_seats"] == 2
    assert slot["meeting_link"] == "https://meet.example.com/abc"


@pytest.mark.parametrize("status", ["draft", "booking_open", "closed"])
def test_slots_only_during_slot_creation(client, examiner_h, setup_exam, status):
    ids = setup_exam(status=status)
    response = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h, json=slot_payload())
    assert response.status_code == 409


def test_slot_creation_respects_window_dates(app, client, examiner_h, setup_exam):
    from helpers import hours_from_now

    from backend.models import Examination

    ids = setup_exam(status="slot_creation")
    with app.app_context():
        exam = db.session.get(Examination, ids["exam"])
        exam.slot_creation_start = hours_from_now(5)  # status open but window not yet
        db.session.commit()
    response = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h, json=slot_payload())
    assert response.status_code == 409
    assert "opens on" in response.get_json()["error"]


def test_unassigned_examination_is_not_found(client, admin_h, examiner_h, users, setup_exam):
    ids = setup_exam(status="slot_creation")
    client.delete(f"/api/admin/examinations/{ids['exam']}/examiners/{users['examiner']}", headers=admin_h)
    response = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h, json=slot_payload())
    assert response.status_code == 404


def test_slot_rules(client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation", duration=30)
    url = f"/api/examiner/examinations/{ids['exam']}/slots"
    too_short = client.post(url, headers=examiner_h, json=slot_payload(end="10:20"))
    assert "at least 30 minutes" in too_short.get_json()["errors"]["end_time"]
    backwards = client.post(url, headers=examiner_h, json=slot_payload(start="11:00", end="10:00"))
    assert "after the start" in backwards.get_json()["errors"]["end_time"]
    past = client.post(url, headers=examiner_h, json=slot_payload(day_offset=-1))
    assert "future" in past.get_json()["errors"]["exam_date"]
    bad_link = client.post(url, headers=examiner_h, json=slot_payload(meeting_link="ftp://x"))
    assert "meeting_link" in bad_link.get_json()["errors"]

    assert client.post(url, headers=examiner_h, json=slot_payload()).status_code == 201
    overlap = client.post(url, headers=examiner_h, json=slot_payload(start="10:15", end="10:45"))
    assert "Overlaps" in overlap.get_json()["errors"]["start_time"]


def test_edit_and_remove_slot(client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation")
    slot_id = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h,
                          json=slot_payload()).get_json()["slot"]["id"]
    response = client.put(f"/api/examiner/slots/{slot_id}", headers=examiner_h, json=slot_payload(capacity=5))
    assert response.get_json()["slot"]["capacity"] == 5
    response = client.delete(f"/api/examiner/slots/{slot_id}", headers=examiner_h)
    assert response.get_json()["outcome"] == "deleted"


def test_slots_cannot_change_after_booking_begins(client, examiner_h, setup_exam):
    ids = setup_exam(status="booking_open", slots=[("examiner", 3, "10:00", 2)])
    slot_id = ids["slots"][0]
    assert client.put(f"/api/examiner/slots/{slot_id}", headers=examiner_h, json=slot_payload()).status_code == 409
    assert client.delete(f"/api/examiner/slots/{slot_id}", headers=examiner_h).status_code == 409


def test_cannot_touch_another_examiners_slot(client, examiner2_h, setup_exam):
    ids = setup_exam(status="slot_creation", slots=[("examiner", 3, "10:00", 2)])
    assert client.put(f"/api/examiner/slots/{ids['slots'][0]}", headers=examiner2_h, json=slot_payload()).status_code == 404


def test_dashboard_counts(client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3), ("examiner", 3, "10:00", 3)])
    book(ids["slots"][0])
    book(ids["slots"][1], student_key="student2")
    data = client.get("/api/examiner/dashboard", headers=examiner_h).get_json()
    assert data["counts"]["assigned_exams"] == 1
    assert data["counts"]["slots"] == 2
    assert data["counts"]["booked_students"] == 2
    assert data["counts"]["pending_evaluations"] == 1  # only the slot that has started


def test_booked_students_only_from_own_slots(client, examiner_h, examiner2_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3), ("examiner2", -1, "12:00", 3)])
    book(ids["slots"][0])
    book(ids["slots"][1], student_key="student2")
    mine = client.get(f"/api/examiner/examinations/{ids['exam']}/students", headers=examiner_h).get_json()
    assert [b["student"]["email"] for b in mine["bookings"]] == ["student@example.com"]
    assert mine["bookings"][0]["can_evaluate"] is True


def test_draft_then_submit_evaluation(app, client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)], maximum_marks=50)
    booking_id = book(ids["slots"][0])
    concepts, communication = ids["criteria"]
    url = f"/api/examiner/bookings/{booking_id}/evaluation"

    draft = client.put(url, headers=examiner_h, json={"scores": {str(concepts): 8}, "remarks": "Good"})
    assert draft.status_code == 200
    assert draft.get_json()["evaluation"]["status"] == "draft"
    assert draft.get_json()["evaluation"]["total_marks"] is None

    incomplete = client.put(url, headers=examiner_h, json={"scores": {str(concepts): 8}, "submit": True})
    assert f"score_{communication}" in incomplete.get_json()["errors"]

    too_high = client.put(url, headers=examiner_h, json={"scores": {str(concepts): 11, str(communication): 5}, "submit": True})
    assert too_high.status_code == 400

    submitted = client.put(url, headers=examiner_h,
                           json={"scores": {str(concepts): 8, str(communication): 4}, "remarks": "Well done", "submit": True})
    evaluation = submitted.get_json()["evaluation"]
    # 8/10*60% + 4/5*40% of 50 = 24 + 16 = 40
    assert evaluation["total_marks"] == 40
    assert evaluation["status"] == "submitted"
    assert evaluation["examiner"]["email"] == "examiner@example.com"
    with app.app_context():
        assert db.session.get(Booking, booking_id).status == "completed"

    locked = client.put(url, headers=examiner_h, json={"scores": {str(concepts): 1, str(communication): 1}, "submit": True})
    assert locked.status_code == 409


def test_cannot_evaluate_before_slot_starts(client, examiner_h, setup_exam, book):
    ids = setup_exam(status="booking_open", slots=[("examiner", 3, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    response = client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h, json={"scores": {}})
    assert response.status_code == 409
    assert "once their slot has started" in response.get_json()["error"]


def test_cannot_evaluate_without_complete_rubric(client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)], rubric=False)
    booking_id = book(ids["slots"][0])
    response = client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h, json={"scores": {}})
    assert "100%" in response.get_json()["error"]


def test_examiner_can_only_evaluate_own_students(client, examiner2_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    assert client.get(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner2_h).status_code == 404


def test_complete_slot(app, client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    slot_id = ids["slots"][0]
    blocked = client.post(f"/api/examiner/slots/{slot_id}/complete", headers=examiner_h)
    assert "need a submitted evaluation" in blocked.get_json()["error"]

    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 5, str(communication): 5}, "submit": True})
    assert client.post(f"/api/examiner/slots/{slot_id}/complete", headers=examiner_h).status_code == 200
    with app.app_context():
        assert db.session.get(ExaminationSlot, slot_id).status == "completed"


def test_evaluation_records_examiner(app, client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h, json={"scores": {}})
    with app.app_context():
        evaluation = Evaluation.query.filter_by(booking_id=booking_id).one()
        assert evaluation.examiner.email == "examiner@example.com"


def test_complete_examination(app, client, examiner_h, examiner2_h, setup_exam, book):
    from backend.models import Examination

    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3), ("examiner2", -1, "12:00", 3)])
    booking_id = book(ids["slots"][0])
    url = f"/api/examiner/examinations/{ids['exam']}/complete"
    blocked = client.post(url, headers=examiner_h)
    assert blocked.status_code == 409
    assert "1 booked student(s)" in blocked.get_json()["error"]

    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 5, str(communication): 5}, "submit": True})
    done = client.post(url, headers=examiner_h)
    assert done.status_code == 200
    assert done.get_json()["examination"]["my_completed"] is True
    with app.app_context():
        assert db.session.get(ExaminationSlot, ids["slots"][1]).status == "available"  # other examiner's slot
        assert db.session.get(Examination, ids["exam"]).status == "closed"

    # The last examiner finishing completes the examination itself.
    assert client.post(url, headers=examiner2_h).status_code == 200
    with app.app_context():
        assert db.session.get(Examination, ids["exam"]).status == "completed"
    assert client.post(url, headers=examiner_h).status_code == 409


def test_cannot_complete_examination_before_slots_happen(client, examiner_h, setup_exam):
    ids = setup_exam(status="booking_open", slots=[("examiner", 3, "10:00", 3)])
    response = client.post(f"/api/examiner/examinations/{ids['exam']}/complete", headers=examiner_h)
    assert "not taken place yet" in response.get_json()["error"]


def test_slot_must_start_after_booking_opens(client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation")  # booking opens in ~25 hours
    tomorrow_early = client.post(f"/api/examiner/examinations/{ids['exam']}/slots", headers=examiner_h,
                                 json=slot_payload(day_offset=1, start="00:00", end="00:30"))
    assert "after booking opens" in tomorrow_early.get_json()["errors"]["exam_date"]


def test_mark_absent(app, client, examiner_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/examiner/bookings/{booking_id}/absent", headers=examiner_h, json={})
    evaluation = response.get_json()["evaluation"]
    assert evaluation["is_absent"] is True
    assert evaluation["total_marks"] == 0
    assert evaluation["remarks"] == "Absent"
    assert {s["marks_awarded"] for s in evaluation["scores"]} == {0}
    # Locked afterwards, and the examination can now be completed.
    assert client.post(f"/api/examiner/bookings/{booking_id}/absent", headers=examiner_h, json={}).status_code == 409
    assert client.post(f"/api/examiner/examinations/{ids['exam']}/complete", headers=examiner_h).status_code == 200


def test_cannot_mark_absent_before_slot_starts(client, examiner_h, setup_exam, book):
    ids = setup_exam(status="booking_open", slots=[("examiner", 3, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/examiner/bookings/{booking_id}/absent", headers=examiner_h, json={"remarks": "x"})
    assert response.status_code == 409


def test_split_into_slots(app, client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation", duration=30)
    url = f"/api/examiner/examinations/{ids['exam']}/slots/bulk"
    response = client.post(url, headers=examiner_h, json=slot_payload(start="10:00", end="11:40", slot_minutes=30))
    assert response.status_code == 201
    slots = response.get_json()["slots"]
    # 100 minutes -> three 30-minute slots, the 10 leftover minutes are skipped.
    assert [(s["start_time"], s["end_time"]) for s in slots] == [("10:00", "10:30"), ("10:30", "11:00"), ("11:00", "11:30")]


def test_split_is_all_or_nothing(app, client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation", duration=30)
    single = f"/api/examiner/examinations/{ids['exam']}/slots"
    client.post(single, headers=examiner_h, json=slot_payload(start="11:00", end="11:30"))
    response = client.post(f"{single}/bulk", headers=examiner_h, json=slot_payload(start="10:00", end="12:00", slot_minutes=30))
    assert response.status_code == 400
    assert response.get_json()["error"].startswith("Slot 11:00-11:30")
    with app.app_context():
        assert ExaminationSlot.query.count() == 1


def test_split_limits(client, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation", duration=15)
    url = f"/api/examiner/examinations/{ids['exam']}/slots/bulk"
    too_many = client.post(url, headers=examiner_h, json=slot_payload(start="00:00", end="23:59", slot_minutes=15))
    assert "at most 48" in too_many.get_json()["errors"]["end_time"]
    too_short = client.post(url, headers=examiner_h, json=slot_payload(start="10:00", end="11:00", slot_minutes=10))
    assert "at least 15 minutes" in too_short.get_json()["errors"]["slot_minutes"]
