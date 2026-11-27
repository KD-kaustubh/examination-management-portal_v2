from helpers import hours_from_now

from backend.models import Booking, Examination, ExaminationSlot, ExportJob, db


def test_catalog_hides_drafts_and_flags_bookable(client, student_h, setup_exam):
    setup_exam(status="draft")
    open_ids = setup_exam(status="booking_open")
    setup_exam(status="slot_creation")
    exams = client.get("/api/student/examinations", headers=student_h).get_json()["examinations"]
    assert len(exams) == 2
    assert {e["id"]: e["bookable"] for e in exams}[open_ids["exam"]] is True
    bookable = client.get("/api/student/examinations?bookable=1", headers=student_h).get_json()["examinations"]
    assert [e["id"] for e in bookable] == [open_ids["exam"]]


def test_catalog_search_and_filter(client, student_h, setup_exam):
    setup_exam(status="booking_open")
    assert client.get("/api/student/examinations?q=viva", headers=student_h).get_json()["examinations"]
    assert client.get("/api/student/examinations?q=nothing", headers=student_h).get_json()["examinations"] == []
    assert client.get("/api/student/examinations?exam_type=practical", headers=student_h).get_json()["examinations"] == []


def test_draft_examination_is_not_visible(client, student_h, setup_exam):
    ids = setup_exam(status="draft")
    assert client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h).status_code == 404


def test_book_slot_and_seats_update(client, student_h, setup_exam, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    slot_id = ids["slots"][0]
    before = client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h).get_json()
    assert before["slots"][0]["available_seats"] == 2

    response = client.post(f"/api/student/slots/{slot_id}/book", headers=student_h)
    assert response.status_code == 201
    assert response.get_json()["booking"]["status"] == "booked"

    # The cached schedule was invalidated by the booking.
    after = client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h).get_json()
    assert after["slots"][0]["available_seats"] == 1
    assert after["my_booking"]["slot"]["id"] == slot_id
    assert any("Booking confirmed" in m["Subject"] for m in outbox)


def test_slot_becomes_full_and_overbooking_is_blocked(app, client, student_h, student2_h, create_user, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1)])
    slot_id = ids["slots"][0]
    assert client.post(f"/api/student/slots/{slot_id}/book", headers=student_h).status_code == 201
    with app.app_context():
        assert db.session.get(ExaminationSlot, slot_id).status == "full"
    response = client.post(f"/api/student/slots/{slot_id}/book", headers=student2_h)
    assert response.status_code == 409
    assert response.get_json()["error"] == "This slot is full."


def test_one_booking_per_examination(client, student_h, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2), ("examiner2", 3, "10:00", 2)])
    assert client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h).status_code == 201
    again = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h)
    assert again.get_json()["error"] == "You have already booked this slot."
    other = client.post(f"/api/student/slots/{ids['slots'][1]}/book", headers=student_h)
    assert other.status_code == 409
    assert other.get_json()["error"] == "You already have a booking for this examination."


def test_booking_only_while_booking_is_open(app, client, student_h, setup_exam):
    ids = setup_exam(status="closed", slots=[("examiner", 3, "10:00", 2)])
    response = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h)
    assert response.status_code == 409
    assert response.get_json()["error"] == "Booking is not open for this examination."

    # Status open but the deadline has passed.
    with app.app_context():
        exam = db.session.get(Examination, ids["exam"])
        exam.status = "booking_open"
        exam.booking_end = hours_from_now(-1)
        exam.booking_start = hours_from_now(-5)
        exam.slot_creation_end = hours_from_now(-6)
        db.session.commit()
    response = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h)
    assert "Booking closed on" in response.get_json()["error"]


def test_slot_of_deactivated_examiner_is_hidden_and_unbookable(app, client, admin_h, student_h, users, setup_exam):
    ids = setup_exam(slots=[("examiner2", 3, "10:00", 2)])
    client.patch(f"/api/admin/examiners/{users['examiner2']}/active", headers=admin_h, json={"active": False})
    detail = client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h).get_json()
    assert detail["slots"] == []
    assert client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h).status_code == 409


def test_cancel_before_deadline_and_rebook(app, client, student_h, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 1), ("examiner2", 3, "12:00", 1)])
    booking = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h).get_json()["booking"]
    assert booking["can_cancel"] is True
    response = client.post(f"/api/student/bookings/{booking['id']}/cancel", headers=student_h)
    assert response.get_json()["booking"]["status"] == "cancelled"
    with app.app_context():
        assert db.session.get(ExaminationSlot, ids["slots"][0]).status == "available"
    assert client.post(f"/api/student/slots/{ids['slots'][1]}/book", headers=student_h).status_code == 201
    data = client.get("/api/student/bookings", headers=student_h).get_json()
    assert len(data["upcoming"]) == 1
    assert [b["status"] for b in data["history"]] == ["cancelled"]


def test_cannot_cancel_after_deadline(app, client, student_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    response = client.post(f"/api/student/bookings/{booking_id}/cancel", headers=student_h)
    assert response.status_code == 409
    assert "deadline" in response.get_json()["error"]


def test_cannot_cancel_someone_elses_booking(client, student2_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    assert client.post(f"/api/student/bookings/{booking_id}/cancel", headers=student2_h).status_code == 404


def test_dashboard(client, student_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    setup_exam(slots=[("examiner", 4, "10:00", 2)])
    book(ids["slots"][0])
    data = client.get("/api/student/dashboard", headers=student_h).get_json()
    assert data["counts"]["upcoming"] == 1
    assert data["counts"]["available_exams"] == 1
    assert data["counts"]["available_slots"] == 1


def evaluate_and_publish(client, admin_h, examiner_h, ids, booking_id):
    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 10, str(communication): 5}, "remarks": "Excellent", "submit": True})
    return client.post(f"/api/admin/examinations/{ids['exam']}/publish", headers=admin_h)


def test_results_visible_only_after_publication(client, admin_h, examiner_h, student_h, student2_h, setup_exam, book, outbox):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    assert client.get("/api/student/results", headers=student_h).get_json()["results"] == []

    response = evaluate_and_publish(client, admin_h, examiner_h, ids, booking_id)
    assert response.status_code == 200

    results = client.get("/api/student/results", headers=student_h).get_json()["results"]
    assert results[0]["total_marks"] == 100
    assert results[0]["remarks"] == "Excellent"
    detail = client.get(f"/api/student/results/{results[0]['id']}", headers=student_h).get_json()["result"]
    assert [s["criterion_name"] for s in detail["scores"]] == ["Concepts", "Communication"]
    # The scorecard is a Vue page built from this result; there is no Jinja-rendered page.
    assert client.get(f"/api/student/results/{results[0]['id']}/scorecard", headers=student_h).status_code == 404
    # Another student cannot open it.
    assert client.get(f"/api/student/results/{results[0]['id']}", headers=student2_h).status_code == 404
    assert any(m["Subject"].startswith("Results published") for m in outbox)


def test_export_history_csv(app, client, student_h, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    response = client.post("/api/student/exports", headers=student_h)
    assert response.status_code == 202
    job = response.get_json()["export"]
    # Tasks run eagerly in tests, so the job is already done.
    status = client.get(f"/api/student/exports/{job['id']}", headers=student_h).get_json()["export"]
    assert status["status"] == "done" and status["row_count"] == 1

    download = client.get(f"/api/student/exports/{job['id']}/download", headers=student_h)
    lines = download.get_data(as_text=True).strip().splitlines()
    assert lines[0].startswith("Student ID,Student Name,Examination Name")
    assert "Viva" in lines[1] and "Proctor P" in lines[1] and "Exa Miner" not in lines[1] and lines[1].endswith("Booked")

    alert = next(m for m in outbox if m["Subject"] == "Your examination history export is ready")
    assert any(part.get_filename() == "examination_history.csv" for part in alert.iter_attachments())


def test_export_is_private(client, student_h, student2_h):
    job = client.post("/api/student/exports", headers=student_h).get_json()["export"]
    assert client.get(f"/api/student/exports/{job['id']}", headers=student2_h).status_code == 404
    assert client.get(f"/api/student/exports/{job['id']}/download", headers=student2_h).status_code == 404


def test_marks_hidden_in_export_until_published(app, client, examiner_h, student_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 10, str(communication): 5}, "submit": True})
    job = client.post("/api/student/exports", headers=student_h).get_json()["export"]
    row = client.get(f"/api/student/exports/{job['id']}/download", headers=student_h).get_data(as_text=True).splitlines()[1]
    assert ",,100.0,Completed" in row  # marks column empty, max marks 100
    with app.app_context():
        assert db.session.get(Booking, booking_id).status == "completed"


def test_dashboard_lists_available_slots(client, student_h, setup_exam, book):
    booked = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    open_exam = setup_exam(slots=[("examiner", 4, "10:00", 2), ("examiner2", 4, "12:00", 1)])
    book(booked["slots"][0])
    book(open_exam["slots"][1], student_key="student2")  # now full
    slots = client.get("/api/student/dashboard", headers=student_h).get_json()["available_slots"]
    assert [s["id"] for s in slots] == [open_exam["slots"][0]]
    assert slots[0]["exam_name"] == "Viva"


def test_students_see_proctor_ids_not_examiner_names(app, client, student_h, admin_h, setup_exam, book, outbox):
    from backend.models import User

    with app.app_context():
        proctor_id = User.query.filter_by(email="examiner@example.com").one().proctor_id
    assert proctor_id[0] == "P" and len(proctor_id) == 4 and proctor_id[1:].isdigit()

    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    detail = client.get(f"/api/student/examinations/{ids['exam']}", headers=student_h)
    booking = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h)
    bookings = client.get("/api/student/bookings", headers=student_h)
    for response in (detail, booking, bookings):
        text = response.get_data(as_text=True)
        assert "Exa Miner" not in text and "examiner@example.com" not in text
        assert proctor_id in text
    assert detail.get_json()["slots"][0]["examiner"] == {"proctor_id": proctor_id}
    confirmation = outbox[-1].get_body(("html",)).get_content()
    assert f"Proctor {proctor_id}" in confirmation and "Exa Miner" not in confirmation
    # Staff still see names.
    admin_view = client.get("/api/admin/bookings", headers=admin_h).get_json()["bookings"][0]
    assert admin_view["slot"]["examiner"]["name"] == "Exa Miner"


def test_proctor_ids_only_for_examiners(app, users):
    from backend.models import User

    with app.app_context():
        ids = {u.role: u.proctor_id for u in User.query.all()}
        examiner_ids = [u.proctor_id for u in User.query.filter_by(role="examiner")]
    assert ids["admin"] is None and ids["student"] is None
    assert len(set(examiner_ids)) == len(examiner_ids) == 2


def test_stale_export_does_not_block_new_ones(app, client, users, student_h):
    with app.app_context():
        stuck = ExportJob(user_id=users["student"], status="running", created_at=hours_from_now(-1))
        db.session.add(stuck)
        db.session.commit()
        stuck_id = stuck.id
    job = client.post("/api/student/exports", headers=student_h).get_json()["export"]
    assert job["id"] != stuck_id
    with app.app_context():
        assert db.session.get(ExportJob, stuck_id).status == "failed"


def test_booking_emails_carry_a_calendar_invite(client, student_h, setup_exam, outbox):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    booking = client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h).get_json()["booking"]
    confirmed = next(m for m in outbox if m["Subject"].startswith("Booking confirmed"))
    invite = next(p for p in confirmed.iter_attachments() if p.get_filename() == "examination.ics").get_content()
    assert "METHOD:PUBLISH" in invite and f"UID:booking-{booking['id']}@emp" in invite
    assert "DTSTART:" in invite and "T043000Z" in invite  # 10:00 IST is 04:30 UTC
    assert "Proctor P" in invite and "Exa Miner" not in invite

    client.post(f"/api/student/bookings/{booking['id']}/cancel", headers=student_h)
    cancelled = next(m for m in outbox if m["Subject"].startswith("Booking cancelled"))
    invite = next(p for p in cancelled.iter_attachments() if p.get_filename() == "examination.ics").get_content()
    assert "METHOD:CANCEL" in invite and "STATUS:CANCELLED" in invite


def test_results_include_the_class_average(client, admin_h, examiner_h, student_h, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    concepts, communication = ids["criteria"]
    mine, other = book(ids["slots"][0], "student"), book(ids["slots"][0], "student2")
    client.put(f"/api/examiner/bookings/{other}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 5, str(communication): 0}, "submit": True})  # 30 / 100
    evaluate_and_publish(client, admin_h, examiner_h, ids, mine)  # 100 / 100
    result = client.get("/api/student/results", headers=student_h).get_json()["results"][0]
    assert result["percentage"] == 100.0 and result["class_average_percent"] == 65.0
