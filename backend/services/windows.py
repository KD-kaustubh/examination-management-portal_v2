"""Examination timeline rules.

An examination's stage is controlled by the Admin through its status
(draft -> slot_creation -> booking_open -> closed -> completed). The window
dates bound each stage: examiners may create slots only while the status is
slot_creation *and* the slot-creation window is open, and students may book
only while the status is booking_open *and* the booking window is open.
"""

from datetime import datetime, timedelta

from backend.models import Course, Examination, utcnow
from backend.utils import ApiError, display_local, now_local

STATUS_LABELS = {
    "draft": "Draft",
    "slot_creation": "Slot Creation",
    "booking_open": "Booking Open",
    "closed": "Closed",
    "completed": "Completed",
}


def window_state(start, end):
    """Where "now" sits relative to a window stored in UTC."""
    if start is None or end is None:
        return "not_set"
    now = utcnow()
    if now < start:
        return "upcoming"
    if now > end:
        return "closed"
    return "open"


def slot_window_state(exam):
    return window_state(exam.slot_creation_start, exam.slot_creation_end)


def booking_window_state(exam):
    return window_state(exam.booking_start, exam.booking_end)


def slot_creation_block_reason(exam):
    """Why examiners cannot create or edit slots now, or None if they can."""
    if exam.status != "slot_creation":
        if exam.status == "draft":
            return "Slot creation has not been opened by the Admin yet."
        return "Slot creation is closed for this examination."
    state = slot_window_state(exam)
    if state == "not_set":
        return "Slot creation is not available: the Admin has not set a slot-creation window."
    if state == "upcoming":
        return f"Slot creation opens on {display_local(exam.slot_creation_start)}."
    if state == "closed":
        return f"Slot creation closed on {display_local(exam.slot_creation_end)}."
    return None


def booking_open_block_reason(exam):
    """Why students cannot book (or cancel) for this examination now, or None."""
    if exam.course.status != "active":
        return "This examination's course has been archived, so it cannot be booked."
    if exam.status != "booking_open":
        return "Booking is not open for this examination."
    state = booking_window_state(exam)
    if state == "not_set":
        return "Booking is not open for this examination."
    if state == "upcoming":
        return f"Booking opens on {display_local(exam.booking_start)}."
    if state == "closed":
        return f"Booking closed on {display_local(exam.booking_end)}."
    return None


def is_bookable(exam):
    return booking_open_block_reason(exam) is None


def bookable_filter(query):
    """Restrict an Examination query (already joined to Course) to bookable ones."""
    now = utcnow()
    return query.filter(
        Course.status == "active",
        Examination.status == "booking_open",
        Examination.booking_start <= now,
        Examination.booking_end >= now,
    )


def status_change_block_reason(exam, status):
    if exam.results_published and status != "completed":
        return "Results are published, so this examination stays completed."
    has_slot_window = exam.slot_creation_start is not None and exam.slot_creation_end is not None
    has_booking_window = exam.booking_start is not None and exam.booking_end is not None
    if status == "slot_creation" and not has_slot_window:
        return "Set the slot creation window before opening slot creation."
    if status in ("booking_open", "closed", "completed") and not (has_slot_window and has_booking_window):
        return "Set both the slot creation and booking windows first."
    return None


WINDOWS = {"slot_creation": ("slot_creation_start", "slot_creation_end"), "booking": ("booking_start", "booking_end")}
WINDOW_LABELS = {"slot_creation": "slot creation", "booking": "booking"}


def _open_window(exam, window, now):
    start, end = WINDOWS[window]
    if getattr(exam, end) <= now:
        raise ApiError(
            f"The {WINDOW_LABELS[window]} window closed on {display_local(getattr(exam, end))}. "
            "Set a later closing time first.", 409,
        )
    if getattr(exam, start) > now:
        setattr(exam, start, now)


def _close_window(exam, window, moment):
    start, end = WINDOWS[window]
    if getattr(exam, end) is not None and getattr(exam, end) > moment:
        setattr(exam, end, moment)
    if getattr(exam, start) is not None and getattr(exam, start) >= getattr(exam, end):
        setattr(exam, start, getattr(exam, end) - timedelta(minutes=1))


def apply_status(exam, status):
    """Change the stage and make the window dates agree with it.

    Opening a stage starts its window now (if it would start later); leaving
    a stage ends its window a second ago (if it would end later). This is the
    Admin's "open now" / "close now".
    """
    reason = status_change_block_reason(exam, status)
    if reason:
        raise ApiError(reason, 409)
    now = utcnow().replace(microsecond=0)
    just_before = now - timedelta(seconds=1)

    if exam.status == "slot_creation" and status != "slot_creation":
        _close_window(exam, "slot_creation", just_before)
    if exam.status == "booking_open" and status != "booking_open":
        _close_window(exam, "booking", just_before)
    if status == "slot_creation":
        _open_window(exam, "slot_creation", now)
    elif status == "booking_open":
        _close_window(exam, "slot_creation", just_before)
        _open_window(exam, "booking", now)
    elif status in ("closed", "completed"):
        for window in WINDOWS:
            _close_window(exam, window, just_before)

    # Booking may never open before slot creation closes.
    if exam.booking_start is not None and exam.slot_creation_end > exam.booking_start:
        exam.slot_creation_end = exam.booking_start
        if exam.slot_creation_start >= exam.slot_creation_end:
            exam.slot_creation_start = exam.slot_creation_end - timedelta(minutes=1)
    exam.status = status


def slot_start_local(slot):
    return datetime.combine(slot.exam_date, slot.start_time)


def slot_has_started(slot):
    return slot_start_local(slot) <= now_local()
