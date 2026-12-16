"""Redis cache helpers and Celery jobs (run eagerly in tests)."""

import smtplib
from datetime import date, datetime, timedelta

import pytest
import redis
from kombu.exceptions import OperationalError

from backend import tasks
from backend.cache import Cache, MemoryStore, cached, get_cache, invalidate_exam, schedule_key
from backend.models import Booking, Course, Evaluation, db, utcnow
from backend.utils import ApiError, commit_or_error


def test_memory_store_expiry():
    store = MemoryStore()
    store.setex("a", 1, "x")
    assert store.get("a") == "x"
    store._data["a"] = ("x", 0)  # expired
    assert store.get("a") is None


def test_cached_value_reused_until_invalidated(app):
    with app.app_context():
        calls = []

        def build():
            calls.append(1)
            return {"n": len(calls)}

        assert cached(schedule_key(1), build) == {"n": 1}
        assert cached(schedule_key(1), build) == {"n": 1}
        invalidate_exam(1)
        assert cached(schedule_key(1), build) == {"n": 2}
        assert get_cache().hits == 1


def test_cache_falls_back_when_redis_is_down(app):
    class Broken:
        def get(self, key):
            raise redis.ConnectionError("down")

        setex = delete = get

    with app.app_context():
        cache = Cache("memory://")
        cache.store = Broken()
        assert cache.get_or_set("k", lambda: 42, 10) == 42
        # Skipped (not retried) for a while after the failure.
        assert cache.get_or_set("k", lambda: 43, 10) == 43
        assert not cache._available()


def test_queue_task_survives_missing_broker(app, monkeypatch):
    def fail(*args, **kwargs):
        raise OperationalError("broker down")

    monkeypatch.setattr(tasks.send_booking_email, "apply_async", fail)
    with app.app_context():
        assert tasks.queue_task(tasks.send_booking_email, 1, "booked") is None
        # Circuit open: not even attempted now.
        assert tasks.queue_task(tasks.send_booking_email, 1, "booked") is None


def test_booking_still_works_without_broker(client, student_h, setup_exam, monkeypatch):
    monkeypatch.setattr(tasks, "_broker_down_until", float("inf"))
    ids = setup_exam(slots=[("examiner", 3, "10:00", 2)])
    assert client.post(f"/api/student/slots/{ids['slots'][0]}/book", headers=student_h).status_code == 201


def test_daily_reminders_sent_once_per_day(app, setup_exam, book, outbox):
    ids = setup_exam(slots=[("examiner", 1, "10:00", 3), ("examiner", 5, "10:00", 3)])
    tomorrow_booking = book(ids["slots"][0])
    book(ids["slots"][1], student_key="student2")  # 5 days away: no reminder
    with app.app_context():
        result = tasks.send_daily_reminders.apply().get()
        assert result == {"students": 1, "bookings": 1}
        assert db.session.get(Booking, tomorrow_booking).reminder_sent_on is not None
        assert tasks.send_daily_reminders.apply().get() == {"students": 0, "bookings": 0}

    message = outbox[0]
    assert message["To"] == "student@example.com"
    html = message.get_body(("html",)).get_content()
    for text in ("Viva", "Proctor P", "Tomorrow", "Bring your ID."):
        assert text in html


def test_monthly_report(app, client, examiner_h, setup_exam, book, outbox):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 3)])
    booking_id = book(ids["slots"][0])
    book(ids["slots"][0], student_key="student2")  # left pending
    concepts, communication = ids["criteria"]
    client.put(f"/api/examiner/bookings/{booking_id}/evaluation", headers=examiner_h,
               json={"scores": {str(concepts): 10, str(communication): 5}, "submit": True})

    with app.app_context():
        # Report on the month in which the slot and evaluation happened.
        slot_month = db.session.get(Booking, booking_id).slot.exam_date.replace(day=1)
        evaluated = db.session.query(Evaluation).one().evaluated_at
        assert evaluated.date().replace(day=1) == utcnow().date().replace(day=1)
        stats = tasks.monthly_stats(slot_month)
        assert stats["completed_bookings"] == 1
        assert stats["exams_conducted"] == 1
        assert stats["pending_evaluations"] == 1
        if slot_month == utcnow().date().replace(day=1):
            assert stats["students_evaluated"] == 1
            assert stats["top_examiners"][0]["name"] == "Exa Miner"

        result = tasks.send_monthly_report.apply(args=(slot_month.isoformat(),)).get()
        assert result["recipients"] == 1
    report = outbox[-1]
    assert report["To"] == "admin@example.com"
    assert "Monthly examination report" in report.get_body(("html",)).get_content()


def test_previous_month():
    assert tasks.previous_month(date(2026, 1, 15)) == date(2025, 12, 1)
    assert tasks.next_month(date(2026, 12, 1)) == date(2027, 1, 1)


def test_admin_triggers_jobs(client, admin_h, outbox):
    assert client.post("/api/admin/jobs/reminders", headers=admin_h).status_code == 202
    response = client.post("/api/admin/reports/monthly", headers=admin_h, json={"month": "2026-09"})
    assert response.status_code == 202
    preview = client.get("/api/admin/reports/monthly?month=2026-09", headers=admin_h).get_json()
    assert "September 2026" in preview["html"]
    assert client.get("/api/admin/reports/monthly?month=bad", headers=admin_h).status_code == 400


def test_beat_schedule(app):
    schedule = app.extensions["celery"].conf.beat_schedule
    assert schedule["daily-examination-reminders"]["task"] == "emp.send_daily_reminders"
    assert schedule["monthly-examination-report"]["schedule"].day_of_month == {1}


def test_reminder_window_uses_local_dates(app):
    with app.app_context():
        assert tasks.next_month(date(2026, 2, 1)) - timedelta(days=1) == date(2026, 2, 28)


def test_examiner_views_use_cached_rubric(app, client, admin_h, examiner_h, setup_exam):
    ids = setup_exam(status="slot_creation", rubric=False)
    url = f"/api/examiner/examinations/{ids['exam']}"
    assert client.get(url, headers=examiner_h).get_json()["criteria"] == []
    with app.app_context():
        hits = get_cache().hits
    client.get(url, headers=examiner_h)
    with app.app_context():
        assert get_cache().hits == hits + 1

    client.post(f"/api/admin/examinations/{ids['exam']}/rubric", headers=admin_h,
                json={"criterion_name": "Demo", "maximum_marks": 10, "weightage": 100})
    criteria = client.get(url, headers=examiner_h).get_json()["criteria"]
    assert [c["criterion_name"] for c in criteria] == ["Demo"]


def test_database_errors_do_not_leak_sql(app):
    with app.app_context():
        db.session.add(Course(code="X1", name="A"))
        db.session.commit()
        db.session.add(Course(code="X1", name="B"))  # the unique code is enforced by the database
        with pytest.raises(ApiError) as error:
            commit_or_error("Could not save")
    assert "SQL" not in error.value.message and "UNIQUE" not in error.value.message


def test_monthly_report_uses_local_month(app, users, setup_exam, book):
    ids = setup_exam(status="closed", slots=[("examiner", -1, "10:00", 2)])
    booking_id = book(ids["slots"][0])
    with app.app_context():
        # 31 Jan 20:00 UTC is 1 Feb 01:30 IST, so it belongs to February.
        db.session.get(Booking, booking_id).booked_at = datetime(2026, 1, 31, 20, 0)
        db.session.commit()
        assert tasks.monthly_stats(date(2026, 1, 1))["new_bookings"] == 0
        assert tasks.monthly_stats(date(2026, 2, 1))["new_bookings"] == 1


def failing_mail(monkeypatch, fails):
    """Make send_email refuse the addresses `fails` accepts; returns every address tried."""
    tried = []

    def send(to, *args, **kwargs):
        tried.append(to)
        if fails(to):
            raise smtplib.SMTPRecipientsRefused({to: (550, b"no such mailbox")})

    monkeypatch.setattr(tasks, "send_email", send)
    return tried


def test_one_failed_email_does_not_stop_the_others(app, client, admin_h, setup_exam, book, monkeypatch):
    ids = setup_exam(status="closed", slots=[("examiner", 1, "10:00", 2)])
    bookings = [book(ids["slots"][0], key) for key in ("student", "student2")]
    tried = failing_mail(monkeypatch, lambda to: to == "student@example.com")
    with app.app_context():
        assert tasks.send_daily_reminders.apply().get() == {"students": 1, "bookings": 1}
        # Only the student who got the email is marked, so the other is tried again next time.
        assert [db.session.get(Booking, b).reminder_sent_on is None for b in bookings] == [True, False]
        assert tasks.send_slot_change_emails.apply(args=[ids["slots"][0]]).get() == 1

        for booking_id in bookings:
            booking = db.session.get(Booking, booking_id)
            db.session.add(Evaluation(booking=booking, examiner_id=booking.slot.examiner_id, status="published",
                                      total_marks=50, published_at=utcnow()))
        booking.examination.results_published = True
        db.session.commit()
        assert tasks.send_result_emails.apply(args=[ids["exam"]]).get() == 1
    assert tried == ["student@example.com", "student2@example.com"] * 3


def test_batch_stops_when_the_mail_server_is_down(app, client, admin_h, monkeypatch):
    monkeypatch.setattr(tasks, "_broker_down_until", float("inf"))  # no worker: emails go out in the request
    tried = failing_mail(monkeypatch, lambda to: True)
    rows = "\n".join(f"Student {i},s{i}@example.com" for i in range(10))
    response = client.post("/api/admin/students/import", headers=admin_h, json={"csv": f"name,email\n{rows}"})
    assert response.status_code == 201 and response.get_json()["created"] == 10
    assert "10 welcome email(s) could not be sent" in response.get_json()["message"]
    assert len(tried) == tasks.MAX_FAILED_EMAILS_IN_A_ROW
