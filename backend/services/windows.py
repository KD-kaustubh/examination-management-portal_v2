"""Examination timeline rules.

An examination's stage is controlled by the Admin through its status
(draft -> slot_creation -> booking_open -> closed -> completed). The window
dates bound each stage: examiners may create slots only while the status is
slot_creation *and* the slot-creation window is open, and students may book
only while the status is booking_open *and* the booking window is open.
"""

from datetime import datetime

from backend.models import Course, Examination, utcnow
from backend.utils import display_local, now_local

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
    """Check that the timeline supports the requested status."""
    if exam.results_published and status != "completed":
        return "Results are published, so this examination stays completed."
    has_slot_window = exam.slot_creation_start is not None and exam.slot_creation_end is not None
    has_booking_window = exam.booking_start is not None and exam.booking_end is not None
    if status == "slot_creation" and not has_slot_window:
        return "Set the slot creation window before opening slot creation."
    if status in ("booking_open", "closed", "completed") and not (has_slot_window and has_booking_window):
        return "Set both the slot creation and booking windows first."
    return None


def slot_start_local(slot):
    return datetime.combine(slot.exam_date, slot.start_time)


def slot_has_started(slot):
    return slot_start_local(slot) <= now_local()
