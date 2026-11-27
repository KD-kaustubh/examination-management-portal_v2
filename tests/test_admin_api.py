from datetime import datetime, time, timedelta

from helpers import hours_from_now, local_iso, login

from backend.models import Booking, Evaluation, Examination, db, utcnow
from backend.utils import now_local


def exam_payload(course_id, **overrides):
    payload = {
        "course_id": course_id,
        "name": "MAD2 Viva",
        "exam_type": "viva",
        "duration_minutes": 20,
        "maximum_marks": 100,
        "slot_creation_start": local_iso(hours_from_now(1)),
        "slot_creation_end": local_iso(hours_from_now(24)),
        "booking_start": local_iso(hours_from_now(25)),
        "booking_end": local_iso(hours_from_now(72)),
        "instructions": "Join on time.",
    }
    payload.update(overrides)
    return payload


def create_course(client, admin_h, code="MAD2"):
    response = client.post("/api/admin/courses", headers=admin_h, json={"code": code, "name": "Modern App Dev"})
    assert response.status_code == 201, response.get_json()
    return response.get_json()["course"]["id"]


def test_stats_counts(client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    stats = client.get("/api/admin/stats", headers=admin_h).get_json()["stats"]
    assert stats["courses"] == 1
    assert stats["examinations"] == 1
    assert stats["students"] == 2
    assert stats["examiners"] == 2
    assert stats["slots"] == 1
    assert stats["bookings"] == 1


def test_charts_shape(client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    charts = client.get("/api/admin/charts", headers=admin_h).get_json()
    assert len(charts["booking_trend"]["labels"]) == 30
    assert sum(charts["booking_trend"]["values"]) == 1
    assert charts["popular_exams"]["values"] == [1]
    assert "Exa Miner" in charts["examiner_workload"]["labels"]


def test_course_crud(client, admin_h):
    course_id = create_course(client, admin_h, code="cs-101")
    courses = client.get("/api/admin/courses", headers=admin_h).get_json()["courses"]
    assert courses[0]["code"] == "CS-101"

    duplicate = client.post("/api/admin/courses", headers=admin_h, json={"code": "CS-101", "name": "Again"})
    assert duplicate.status_code == 409

    response = client.put(f"/api/admin/courses/{course_id}", headers=admin_h,
                          json={"code": "CS-101", "name": "Renamed", "status": "archived"})
    assert response.get_json()["course"]["status"] == "archived"
    assert client.delete(f"/api/admin/courses/{course_id}", headers=admin_h).status_code == 200


def test_course_with_examinations_cannot_be_deleted(client, admin_h, setup_exam):
    ids = setup_exam()
    response = client.delete(f"/api/admin/courses/{ids['course']}", headers=admin_h)
    assert response.status_code == 409
    assert "Archive" in response.get_json()["error"]


def test_course_code_validation(client, admin_h):
    response = client.post("/api/admin/courses", headers=admin_h, json={"code": "bad code!", "name": ""})
    assert response.status_code == 400
    assert set(response.get_json()["errors"]) == {"code", "name"}


def test_create_examination_starts_as_draft(client, admin_h):
    course_id = create_course(client, admin_h)
    response = client.post("/api/admin/examinations", headers=admin_h, json=exam_payload(course_id))
    assert response.status_code == 201
    exam = response.get_json()["examination"]
    assert exam["status"] == "draft"
    # A default 100% criterion makes the rubric usable straight away.
    assert exam["rubric_ready"] is True
    rubric = client.get(f"/api/admin/examinations/{exam['id']}/rubric", headers=admin_h).get_json()
    assert [(c["criterion_name"], c["weightage"], c["maximum_marks"]) for c in rubric["criteria"]] == [
        ("Overall performance", 100, 100)
    ]
    assert exam["slot_creation_start"] == exam_payload(course_id)["slot_creation_start"]


def test_examination_timeline_validation(client, admin_h):
    course_id = create_course(client, admin_h)
    payload = exam_payload(
        course_id,
        slot_creation_end=local_iso(hours_from_now(30)),  # after booking opens
        booking_end=local_iso(hours_from_now(20)),  # before booking opens
        exam_type="quiz",
        maximum_marks=0,
    )
    errors = client.post("/api/admin/examinations", headers=admin_h, json=payload).get_json()["errors"]
    assert set(errors) == {"exam_type", "maximum_marks"}

    payload = exam_payload(course_id, booking_end=local_iso(hours_from_now(20)))
    errors = client.post("/api/admin/examinations", headers=admin_h, json=payload).get_json()["errors"]
    assert errors["booking_end"] == "Booking must close after it opens."

    payload = exam_payload(course_id, booking_start=local_iso(hours_from_now(10)))
    errors = client.post("/api/admin/examinations", headers=admin_h, json=payload).get_json()["errors"]
    assert errors["booking_start"] == "Booking cannot open before slot creation closes."

    payload = exam_payload(course_id, booking_end="")
    errors = client.post("/api/admin/examinations", headers=admin_h, json=payload).get_json()["errors"]
    assert "both" in errors["booking_end"]


def test_examination_needs_active_course(client, admin_h):
    course_id = create_course(client, admin_h)
    client.put(f"/api/admin/courses/{course_id}", headers=admin_h, json={"code": "MAD2", "name": "x", "status": "archived"})
    response = client.post("/api/admin/examinations", headers=admin_h, json=exam_payload(course_id))
    assert response.get_json()["errors"]["course_id"] == "Choose an active course."


def test_open_and_close_stages(client, admin_h):
    course_id = create_course(client, admin_h)
    exam_id = client.post("/api/admin/examinations", headers=admin_h, json=exam_payload(course_id)).get_json()["examination"]["id"]
    for status in ("slot_creation", "booking_open", "closed", "completed"):
        response = client.patch(f"/api/admin/examinations/{exam_id}/status", headers=admin_h, json={"status": status})
        assert response.status_code == 200
        assert response.get_json()["examination"]["status"] == status
    bad = client.patch(f"/api/admin/examinations/{exam_id}/status", headers=admin_h, json={"status": "nope"})
    assert bad.status_code == 400


def test_stage_needs_its_window(client, admin_h):
    course_id = create_course(client, admin_h)
    payload = exam_payload(course_id, booking_start="", booking_end="")
    exam_id = client.post("/api/admin/examinations", headers=admin_h, json=payload).get_json()["examination"]["id"]
    response = client.patch(f"/api/admin/examinations/{exam_id}/status", headers=admin_h, json={"status": "booking_open"})
    assert response.status_code == 409
    assert "windows" in response.get_json()["error"]


def test_examination_search_and_filters(client, admin_h, setup_exam):
    setup_exam(status="booking_open")
    setup_exam(status="draft")
    all_exams = client.get("/api/admin/examinations", headers=admin_h).get_json()["examinations"]
    assert len(all_exams) == 2
    open_only = client.get("/api/admin/examinations?status=booking_open", headers=admin_h).get_json()["examinations"]
    assert [e["status"] for e in open_only] == ["booking_open"]
    assert client.get("/api/admin/examinations?q=zzz", headers=admin_h).get_json()["examinations"] == []


def test_locked_fields_after_evaluations(app, client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    with app.app_context():
        db.session.add(Evaluation(booking_id=booking_id))
        db.session.commit()
        exam = db.session.get(Examination, ids["exam"])
        payload = {
            "course_id": exam.course_id, "name": "Renamed", "exam_type": "viva", "duration_minutes": 30,
            "maximum_marks": 50,  # changed: locked
            "slot_creation_start": local_iso(exam.slot_creation_start),
            "slot_creation_end": local_iso(exam.slot_creation_end),
            "booking_start": local_iso(exam.booking_start), "booking_end": local_iso(exam.booking_end),
        }
    response = client.put(f"/api/admin/examinations/{ids['exam']}", headers=admin_h, json=payload)
    assert response.status_code == 409
    assert list(response.get_json()["errors"]) == ["maximum_marks"]

    payload["maximum_marks"] = 100
    assert client.put(f"/api/admin/examinations/{ids['exam']}", headers=admin_h, json=payload).status_code == 200


def test_examination_with_slots_cannot_be_deleted(client, admin_h, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    assert client.delete(f"/api/admin/examinations/{ids['exam']}", headers=admin_h).status_code == 409
    empty = setup_exam()
    assert client.delete(f"/api/admin/examinations/{empty['exam']}", headers=admin_h).status_code == 200


def test_rubric_weightage_cannot_exceed_100(client, admin_h, setup_exam):
    ids = setup_exam(rubric=False)
    url = f"/api/admin/examinations/{ids['exam']}/rubric"
    assert client.post(url, headers=admin_h, json={"criterion_name": "A", "maximum_marks": 10, "weightage": 70}).status_code == 201
    response = client.post(url, headers=admin_h, json={"criterion_name": "B", "maximum_marks": 10, "weightage": 40})
    assert response.status_code == 400
    assert "Only 30% is left" in response.get_json()["errors"]["weightage"]
    duplicate = client.post(url, headers=admin_h, json={"criterion_name": "a", "maximum_marks": 10, "weightage": 30})
    assert "criterion_name" in duplicate.get_json()["errors"]
    rubric = client.get(url, headers=admin_h).get_json()
    assert rubric["total_weightage"] == 70


def test_rubric_is_cached_and_invalidated(client, admin_h, setup_exam):
    ids = setup_exam(rubric=False)
    url = f"/api/admin/examinations/{ids['exam']}/rubric"
    assert client.get(url, headers=admin_h).get_json()["criteria"] == []
    client.post(url, headers=admin_h, json={"criterion_name": "A", "maximum_marks": 10, "weightage": 100})
    assert len(client.get(url, headers=admin_h).get_json()["criteria"]) == 1


def test_rubric_locked_after_evaluation_starts(app, client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    with app.app_context():
        db.session.add(Evaluation(booking_id=booking_id))
        db.session.commit()
    response = client.delete(f"/api/admin/rubric/{ids['criteria'][0]}", headers=admin_h)
    assert response.status_code == 409
    assert "locked" in response.get_json()["error"]


def test_admin_creates_examiner_who_can_log_in(client, admin_h):
    response = client.post("/api/admin/examiners", headers=admin_h, json={
        "name": "Dr New", "email": "dr.new@example.com", "password": "examiner-pass", "confirm_password": "examiner-pass", "department": "CS",
    })
    assert response.status_code == 201
    headers = login(client, "dr.new@example.com", "examiner-pass")
    assert client.get("/api/examiner/dashboard", headers=headers).status_code == 200


def test_examiner_needs_password_and_unique_email(client, admin_h):
    response = client.post("/api/admin/examiners", headers=admin_h, json={"name": "X", "email": "examiner@example.com"})
    assert response.status_code == 400
    assert "password" in response.get_json()["errors"]
    response = client.post("/api/admin/examiners", headers=admin_h,
                           json={"name": "X", "email": "examiner@example.com", "password": "long-enough", "confirm_password": "long-enough"})
    assert response.status_code == 409


def test_examiner_with_active_bookings_cannot_be_deactivated(client, admin_h, users, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    url = f"/api/admin/examiners/{users['examiner']}/active"
    response = client.patch(url, headers=admin_h, json={"active": False})
    assert response.status_code == 409
    assert "Reassign" in response.get_json()["error"]
    assert client.patch(f"/api/admin/examiners/{users['examiner2']}/active", headers=admin_h,
                        json={"active": False}).status_code == 200


def test_assign_and_unassign_examiner(client, admin_h, users, setup_exam):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    url = f"/api/admin/examinations/{ids['exam']}/examiners"
    assert client.post(url, headers=admin_h, json={"examiner_id": users["examiner"]}).status_code == 409
    assert client.post(url, headers=admin_h, json={"examiner_id": users["student"]}).status_code == 400
    # examiner has a slot, examiner2 does not
    assert client.delete(f"{url}/{users['examiner']}", headers=admin_h).status_code == 409
    assert client.delete(f"{url}/{users['examiner2']}", headers=admin_h).status_code == 200
    assert client.post(url, headers=admin_h, json={"examiner_id": users["examiner2"]}).status_code == 201


def test_students_list_and_search(client, admin_h):
    students = client.get("/api/admin/students?q=other", headers=admin_h).get_json()["students"]
    assert [s["email"] for s in students] == ["student2@example.com"]


def test_global_search(client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    results = client.get("/api/admin/search?q=stu", headers=admin_h).get_json()
    assert {s["email"] for s in results["students"]} == {"student@example.com", "student2@example.com"}
    assert len(results["bookings"]) == 1
    assert client.get("/api/admin/search?q=a", headers=admin_h).status_code == 400


def test_odd_search_input_is_safe(client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    book(ids["slots"][0])
    huge = "9" * 30
    for url in (f"/api/admin/bookings?q={huge}", f"/api/admin/bookings?exam_id={huge}",
                f"/api/admin/slots?examiner_id={huge}", f"/api/admin/examinations?course_id={huge}",
                "/api/admin/bookings?q=%25", "/api/admin/bookings?q=_", "/api/admin/bookings?q=' OR 1=1 --"):
        response = client.get(url, headers=admin_h)
        assert response.status_code == 200, url
    assert client.get(f"/api/admin/bookings?q={huge}", headers=admin_h).get_json()["bookings"] == []
    # Typed numbers no longer match hidden booking ids.
    assert client.get("/api/admin/bookings?q=1234", headers=admin_h).get_json()["bookings"] == []
    assert client.get(f"/api/admin/examinations/{huge}", headers=admin_h).status_code == 404


def test_opening_and_closing_stages_moves_the_windows(app, client, admin_h, examiner_h):
    course_id = create_course(client, admin_h)
    exam = client.post("/api/admin/examinations", headers=admin_h, json=exam_payload(course_id)).get_json()["examination"]
    status_url = f"/api/admin/examinations/{exam['id']}/status"

    # Slot creation was due to open in an hour: "open now" lets examiners start immediately.
    client.patch(status_url, headers=admin_h, json={"status": "slot_creation"})
    with app.app_context():
        stored = db.session.get(Examination, exam["id"])
        assert stored.slot_creation_start <= utcnow()

    # Opening booking closes slot creation now and starts the booking window now.
    client.patch(status_url, headers=admin_h, json={"status": "booking_open"})
    with app.app_context():
        stored = db.session.get(Examination, exam["id"])
        now = utcnow() + timedelta(seconds=1)
        assert stored.slot_creation_end < now and stored.booking_start < now < stored.booking_end
        assert stored.slot_creation_end <= stored.booking_start

    # Closing booking really shuts it: students can no longer book.
    client.patch(status_url, headers=admin_h, json={"status": "closed"})
    detail = client.get(f"/api/admin/examinations/{exam['id']}", headers=admin_h).get_json()["examination"]
    assert detail["booking_window"] == "closed"

    # Reopening a window whose closing time has passed asks for a new closing time.
    response = client.patch(status_url, headers=admin_h, json={"status": "booking_open"})
    assert response.status_code == 409
    assert "Set a later closing time" in response.get_json()["error"]


def test_booking_trend_uses_local_days(app, client, admin_h, setup_exam, book):
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    with app.app_context():
        local_today = now_local().date()
        # 00:30 local today is still "yesterday" in UTC.
        db.session.get(Booking, booking_id).booked_at = datetime.combine(local_today, time(0, 30)) - timedelta(minutes=330)
        db.session.commit()
    trend = client.get("/api/admin/charts", headers=admin_h).get_json()["booking_trend"]
    assert trend["labels"][-1] == local_today.strftime("%d %b") and trend["values"][-1] == 1


IMPORT_CSV = "Name,Email,Phone,Department\nAsha Rao,Asha@Example.com,98765 00001,BS Data Science\nVikram Iyer,vikram@example.com,,\n"


def test_import_students_from_csv(app, client, admin_h, outbox):
    response = client.post("/api/admin/students/import", headers=admin_h, json={"csv": IMPORT_CSV})
    assert response.status_code == 201 and response.get_json()["created"] == 2
    students = client.get("/api/admin/students?q=example.com", headers=admin_h).get_json()["students"]
    assert {s["email"] for s in students} >= {"asha@example.com", "vikram@example.com"}

    welcome = next(m for m in outbox if m["To"] == "asha@example.com")
    body = welcome.get_body(("plain",)).get_content()
    password = body.split("Temporary password")[1].split()[0]
    assert login(client, "asha@example.com", password)


def test_import_is_all_or_nothing(client, admin_h, users):
    bad = ("name,email,phone\nGood One,good@example.com,\n,missing-name@example.com,\n"
           "Dup,student@example.com,\nBad Phone,bp@example.com,123\nTwice,good@example.com,\n")
    response = client.post("/api/admin/students/import", headers=admin_h, json={"csv": bad})
    assert response.status_code == 400
    rows = {e["row"]: e["errors"] for e in response.get_json()["rows"]}
    assert set(rows) == {3, 4, 5, 6}  # header is row 1
    assert "name" in rows[3] and "already exists" in rows[4]["email"] and "phone" in rows[5]
    assert "twice" in rows[6]["email"]
    students = client.get("/api/admin/students?q=good", headers=admin_h).get_json()["students"]
    assert students == []


def test_import_needs_name_and_email_columns(client, admin_h):
    response = client.post("/api/admin/students/import", headers=admin_h, json={"csv": "full name,mail\nA,a@b.co\n"})
    assert response.status_code == 400 and "name" in response.get_json()["error"]
