"""Booking rules: book, cancel, (Admin) reschedule and the waitlist."""

from sqlalchemy.exc import IntegrityError, OperationalError

from backend.models import (
    BOOKING_BOOKED,
    BOOKING_CANCELLED,
    SLOT_AVAILABLE,
    SLOT_FULL,
    Booking,
    ExaminationSlot,
    WaitlistEntry,
    db,
    utcnow,
)
from backend.services.windows import booking_open_block_reason, slot_has_started
from backend.utils import ApiError, not_found

OPEN_SLOT_STATUSES = (SLOT_AVAILABLE, SLOT_FULL)


def active_booking_for(student_id, exam_id):
    """The student's non-cancelled booking for an examination, if any."""
    return Booking.query.filter(
        Booking.student_id == student_id,
        Booking.examination_id == exam_id,
        Booking.status != BOOKING_CANCELLED,
    ).first()


def slot_unavailable_reason(slot):
    """Rules every booking (student or Admin) needs from the target slot."""
    if slot.status not in OPEN_SLOT_STATUSES or not slot.examiner.is_active:
        # A slot is only usable while its examiner's account is active.
        return "This slot is no longer available."
    if slot_has_started(slot):
        return "This slot has already started and can no longer be booked."
    if slot.available_seats() == 0:
        return "This slot is full."
    return None


def booking_block_reason(student, slot):
    """Why this student cannot book the slot, or None if they can."""
    reason = booking_open_block_reason(slot.examination)
    if reason:
        return reason
    existing = active_booking_for(student.id, slot.examination_id)
    if existing is not None:
        if existing.slot_id == slot.id:
            return "You have already booked this slot."
        return "You already have a booking for this examination."
    return slot_unavailable_reason(slot)


def lock_slots(*slots):
    """Postgres: hold the slot rows until commit so seat counts are taken one at a time (no-op on SQLite).

    Call this before checking the rules and before any write, or simultaneous requests can
    deadlock: writing a booking already takes a shared lock on its slot. Several slots are
    always locked in id order. The slots are also reloaded, as they may have changed meanwhile.
    Returns the slots that still exist.
    """
    ids = sorted(slot.id for slot in slots)
    try:
        return ExaminationSlot.query.filter(ExaminationSlot.id.in_(ids)).order_by(
            ExaminationSlot.id).populate_existing().with_for_update().all()
    except OperationalError:
        db.session.rollback()
        raise ApiError("The portal is busy right now. Please try again.", 503)


def _lock_exam_slots(slot):
    """For changes that can touch other slots or students of the examination."""
    lock_slots(*slot.examination.slots)


def _commit_seat(slot, old_slot=None):
    """Commit a booking change (leaving `old_slot`, if given) after rechecking the seat count.

    The slots must be locked already. The count runs inside the same transaction, after our own write. SQLite
    allows one writer at a time; on Postgres the slot row lock does the same,
    so a booking committed by another request is included here and a seat
    can never be oversold.
    """
    try:
        db.session.flush()
        if slot.active_booking_count() > slot.capacity:
            db.session.rollback()
            raise ApiError("This slot is full.", 409)
        slot.refresh_status()
        if old_slot:
            old_slot.refresh_status()
        db.session.commit()
    except IntegrityError:
        # The partial unique index: one active booking per student per examination.
        db.session.rollback()
        raise ApiError("You already have a booking for this examination.", 409)
    except OperationalError:
        db.session.rollback()
        raise ApiError("The portal is busy right now. Please try again.", 503)
    except ValueError:
        db.session.rollback()
        raise ApiError("This booking could not be made.", 409)


def book_slot(student, slot):
    if not lock_slots(slot):
        raise not_found("Slot")  # removed while this request waited
    reason = booking_block_reason(student, slot)
    if reason:
        raise ApiError(reason, 409)
    booking = Booking(student_id=student.id, slot=slot)
    db.session.add(booking)
    _commit_seat(slot)
    drop_waitlist(student.id, slot.examination_id)
    db.session.commit()
    return booking


def cancellation_block_reason(booking):
    """Why this booking cannot be cancelled now, or None if it can."""
    if booking.status == BOOKING_CANCELLED:
        return "This booking is already cancelled."
    if booking.status != BOOKING_BOOKED:
        return "Completed bookings cannot be cancelled."
    if slot_has_started(booking.slot):
        return "This slot has already started, so the booking can no longer be cancelled."
    if booking_open_block_reason(booking.slot.examination) is not None:
        return "Bookings can only be cancelled before the booking deadline, while booking is open."
    return None


def cancel_booking(booking, check_rules=True):
    _lock_exam_slots(booking.slot)
    db.session.refresh(booking)
    if check_rules:
        reason = cancellation_block_reason(booking)
        if reason:
            raise ApiError(reason, 409)
    booking.cancel()  # keeps the row, sets status and cancelled_at
    db.session.flush()
    booking.slot.refresh_status()
    db.session.commit()
    return booking


def reschedule_block_reason(booking, target):
    if booking.status != BOOKING_BOOKED:
        return "Only active (booked) bookings can be rescheduled."
    if booking.evaluation is not None:
        return "This student's evaluation has already started, so the booking cannot be moved."
    if slot_has_started(booking.slot):
        return "This booking's slot has already started, so it cannot be moved."
    if target is None or target.examination_id != booking.examination_id:
        return "Choose a slot of the same examination."
    if target.id == booking.slot_id:
        return "The booking is already in that slot."
    return slot_unavailable_reason(target)


def reschedule_booking(booking, target):
    """Admin: move a booking to another slot (possibly another examiner).

    The booking window is ignored, since this is for exceptional cases.
    """
    _lock_exam_slots(booking.slot)
    db.session.refresh(booking)
    reason = reschedule_block_reason(booking, target)
    if reason:
        raise ApiError(reason, 409)
    old_slot = booking.slot
    booking.rescheduled_from_slot_id = old_slot.id
    booking.rescheduled_at = utcnow()
    booking.reminder_sent_on = None
    booking.slot = target
    _commit_seat(target, old_slot)
    return booking


# Waitlist: students queue for a full slot and are booked automatically when a seat frees up.


def drop_waitlist(student_id, exam_id):
    """Remove the student's waitlist entries for an examination (they have a booking now)."""
    exam_slots = db.session.query(ExaminationSlot.id).filter(ExaminationSlot.examination_id == exam_id)
    WaitlistEntry.query.filter(
        WaitlistEntry.student_id == student_id, WaitlistEntry.slot_id.in_(exam_slots)
    ).delete(synchronize_session=False)


def waitlist_position(entry):
    return WaitlistEntry.query.filter(WaitlistEntry.slot_id == entry.slot_id, WaitlistEntry.id <= entry.id).count()


def join_waitlist(student, slot):
    lock_slots(slot)  # or a seat freed right now would go unnoticed
    reason = booking_open_block_reason(slot.examination)
    if reason:
        raise ApiError(reason, 409)
    if active_booking_for(student.id, slot.examination_id) is not None:
        raise ApiError("You already have a booking for this examination.", 409)
    if slot.status not in OPEN_SLOT_STATUSES or not slot.examiner.is_active or slot_has_started(slot):
        raise ApiError("This slot is no longer available.", 409)
    if slot.available_seats() > 0:
        raise ApiError("This slot is not full, so you can book it directly.", 409)
    entry = WaitlistEntry(slot_id=slot.id, student_id=student.id)
    db.session.add(entry)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ApiError("You are already on the waitlist for this slot.", 409)
    return entry


def leave_waitlist(student, slot_id):
    """Returns the examination id, so the caller can drop cached data."""
    entry = WaitlistEntry.query.filter_by(slot_id=slot_id, student_id=student.id).first()
    if entry is None:
        raise not_found("Waitlist entry")
    exam_id = entry.slot.examination_id
    db.session.delete(entry)
    db.session.commit()
    return exam_id


def fill_from_waitlist(slot):
    """Book waiting students, oldest first, into the slot's free seats; returns the new bookings.

    Only while students could book it themselves (booking open, slot not started).
    """
    if (booking_open_block_reason(slot.examination) or slot.status not in OPEN_SLOT_STATUSES
            or not slot.examiner.is_active or slot_has_started(slot)):
        return []
    # All slots: a waiting student may be getting booked in another slot of this examination right now.
    _lock_exam_slots(slot)
    booked = []
    for entry in WaitlistEntry.query.filter_by(slot_id=slot.id).order_by(WaitlistEntry.id).all():
        if slot.available_seats() == 0:
            break
        student_id = entry.student_id
        if active_booking_for(student_id, slot.examination_id) is None:
            booking = Booking(student_id=student_id, slot=slot)
            db.session.add(booking)
            booked.append(booking)
        # Also removes this entry: the student is booked (now or already) for this examination.
        drop_waitlist(student_id, slot.examination_id)
        db.session.flush()
    slot.refresh_status()
    db.session.commit()  # also releases the locks when nobody was booked
    return booked
