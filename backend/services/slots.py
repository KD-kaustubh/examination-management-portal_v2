"""Examination slot rules for examiners and the Admin.

Slot dates and times are local (IST by default) wall-clock values.
"""

from datetime import datetime, time

from backend.models import (
    BOOKING_CANCELLED,
    BOOKING_COMPLETED,
    ROLE_EXAMINER,
    SLOT_AVAILABLE,
    SLOT_CANCELLED,
    SLOT_COMPLETED,
    Booking,
    Evaluation,
    ExaminationSlot,
    ExaminerAssignment,
    db,
    utcnow,
)
from backend.services.bookings import lock_slots
from backend.services.windows import slot_creation_block_reason, slot_has_started
from backend.utils import ApiError, commit_or_error, display_local, field_error, not_found, now_local, utc_to_local

CLOSED_SLOT_STATUSES = (SLOT_CANCELLED, SLOT_COMPLETED)


def minutes_between(start, end):
    return (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)


def assigned_examination(exam_id, examiner):
    """The examination if the examiner is assigned to it; 404 otherwise."""
    assignment = ExaminerAssignment.query.filter_by(examination_id=exam_id, examiner_id=examiner.id).first()
    if assignment is None:
        raise not_found("Examination")
    return assignment.examination


def own_slot(slot_id, examiner):
    slot = ExaminationSlot.query.filter_by(id=slot_id, examiner_id=examiner.id).first()
    if slot is None:
        raise not_found("Slot")
    return slot


def is_assigned(exam, examiner):
    return (
        ExaminerAssignment.query.filter_by(examination_id=exam.id, examiner_id=examiner.id).first()
        is not None
    )


def find_overlap(examiner_id, exam_date, start, end, exclude_id=None):
    # Two time ranges overlap when each starts before the other ends.
    return ExaminationSlot.query.filter(
        ExaminationSlot.examiner_id == examiner_id,
        ExaminationSlot.exam_date == exam_date,
        ExaminationSlot.status != SLOT_CANCELLED,
        ExaminationSlot.id != exclude_id,
        ExaminationSlot.start_time < end,
        ExaminationSlot.end_time > start,
    ).first()


def overlap_message(overlap, whose="your"):
    return (
        f"Overlaps {whose} {overlap.start_time:%H:%M}-{overlap.end_time:%H:%M} slot "
        f"for {overlap.examination.name} on this date."
    )


def validate_slot(exam, slot, examiner_id, values, admin=False):
    """Check the slot rules. values: exam_date, start_time, end_time, capacity.

    The Admin may move a slot that already has bookings (an exceptional
    reschedule); examiners may only change capacity once students have booked.
    """
    exam_date, start, end, capacity = (
        values["exam_date"], values["start_time"], values["end_time"], values["capacity"]
    )
    errors = {}
    local_now = now_local()
    moved = slot.id is None or (exam_date, start, end) != (slot.exam_date, slot.start_time, slot.end_time)
    if moved:
        if exam_date < local_now.date():
            errors["exam_date"] = "Choose today or a future date."
        elif exam_date == local_now.date() and start < local_now.time().replace(second=0, microsecond=0):
            errors["start_time"] = "For today, choose a start time that has not passed yet."
        # Otherwise no student could ever book it.
        elif exam.booking_start is not None and datetime.combine(exam_date, start) < utc_to_local(exam.booking_start):
            errors["exam_date"] = f"Slots must start after booking opens ({display_local(exam.booking_start)})."
    if end <= start:
        errors["end_time"] = "End time must be after the start time."
    elif minutes_between(start, end) < exam.duration_minutes:
        errors["end_time"] = (
            f"The slot must be at least {exam.duration_minutes} minutes long (the examination duration)."
        )
    if slot.id is not None:
        booked = slot.active_booking_count()
        if capacity < booked:
            errors["capacity"] = f"{booked} student(s) already booked; capacity cannot be lower than that."
        # Booked students chose this date and time, so only the Admin may move it.
        if booked and moved and not admin:
            errors["exam_date"] = (
                f"{booked} student(s) already booked; the date and times cannot be changed. "
                "Only capacity can be edited."
            )
    if not errors:
        overlap = find_overlap(examiner_id, exam_date, start, end, exclude_id=slot.id)
        if overlap is not None:
            errors["start_time"] = overlap_message(overlap, "your" if not admin else "the examiner's")
    if errors:
        raise ApiError("Please correct the highlighted fields.", 400, errors)


def save_slot(exam, slot, examiner_id, values, admin=False):
    if slot.id is not None:
        lock_slots(slot)  # nobody can book while the new capacity is checked
    validate_slot(exam, slot, examiner_id, values, admin=admin)
    slot.examination_id = exam.id
    slot.examiner_id = examiner_id
    slot.exam_date = values["exam_date"]
    slot.start_time = values["start_time"]
    slot.end_time = values["end_time"]
    slot.capacity = values["capacity"]
    slot.meeting_link = values.get("meeting_link")
    slot.notes = values.get("notes")
    if slot.status is None:
        slot.status = SLOT_AVAILABLE
    db.session.add(slot)
    db.session.flush()
    slot.refresh_status()
    commit_or_error("Could not save the slot")
    return slot


MAX_SERIES_SLOTS = 48


def split_times(start, end, minutes):
    """Back-to-back (start, end) pieces; leftover time shorter than one piece is skipped."""
    pieces = []
    begin = start.hour * 60 + start.minute
    finish = end.hour * 60 + end.minute
    while begin + minutes <= finish:
        pieces.append((time(begin // 60, begin % 60), time((begin + minutes) // 60, (begin + minutes) % 60)))
        begin += minutes
    return pieces


def create_slot_series(exam, examiner_id, values, slot_minutes):
    """Split one time range into slots. All of them are created, or none."""
    if slot_minutes < exam.duration_minutes:
        raise field_error(
            "slot_minutes", f"Each slot must be at least {exam.duration_minutes} minutes (the examination duration)."
        )
    pieces = split_times(values["start_time"], values["end_time"], slot_minutes)
    if not pieces:
        raise field_error("end_time", f"The time range is shorter than one {slot_minutes}-minute slot.")
    if len(pieces) > MAX_SERIES_SLOTS:
        raise field_error("end_time", f"That makes {len(pieces)} slots; at most {MAX_SERIES_SLOTS} can be created at once.")

    for start, end in pieces:
        try:
            validate_slot(exam, ExaminationSlot(), examiner_id, {**values, "start_time": start, "end_time": end})
        except ApiError as exc:
            problem = next(iter(exc.errors.values()), exc.message)
            raise ApiError(f"Slot {start:%H:%M}-{end:%H:%M}: {problem} No slots were created.", 400, exc.errors)

    slots = []
    for start, end in pieces:
        slot = ExaminationSlot(
            examination_id=exam.id, examiner_id=examiner_id, exam_date=values["exam_date"], start_time=start,
            end_time=end, capacity=values["capacity"], meeting_link=values.get("meeting_link"),
            notes=values.get("notes"), status=SLOT_AVAILABLE,
        )
        db.session.add(slot)
        slots.append(slot)
    commit_or_error("Could not create the slots")
    return slots


def examiner_edit_block_reason(slot):
    if slot.status in CLOSED_SLOT_STATUSES:
        return f"{slot.status.capitalize()} slots cannot be edited."
    return slot_creation_block_reason(slot.examination)


def remove_slot(slot):
    """Delete a slot nobody ever booked; otherwise mark it cancelled.

    A slot with active bookings is never removed, so no student is stranded.
    Returns "deleted" or "cancelled".
    """
    lock_slots(slot)
    if slot.status == SLOT_CANCELLED:
        raise ApiError("This slot is already cancelled.", 409)
    if slot.status == SLOT_COMPLETED:
        raise ApiError("Completed slots cannot be removed.", 409)
    booked = slot.active_booking_count()
    if booked:
        raise ApiError(
            f"This slot has {booked} active booking(s), so it cannot be removed. "
            "Ask the Admin to reschedule those students first.",
            409,
        )
    has_history = (
        Booking.query.filter(
            (Booking.slot_id == slot.id) | (Booking.rescheduled_from_slot_id == slot.id)
        ).first()
        is not None
    )
    if has_history:
        slot.status = SLOT_CANCELLED
        db.session.commit()
        return "cancelled"
    db.session.delete(slot)
    db.session.commit()
    return "deleted"


def complete_slot(slot):
    """Mark a finished slot completed once every booked student is evaluated."""
    if slot.status == SLOT_COMPLETED:
        raise ApiError("This slot is already completed.", 409)
    if slot.status == SLOT_CANCELLED:
        raise ApiError("Cancelled slots cannot be completed.", 409)
    if not slot_has_started(slot):
        raise ApiError("A slot can be marked completed only after it has started.", 409)
    pending = Booking.query.filter(
        Booking.slot_id == slot.id, Booking.status != BOOKING_CANCELLED, Booking.status != BOOKING_COMPLETED
    ).count()
    if pending:
        raise ApiError(f"{pending} booked student(s) still need a submitted evaluation.", 409)
    slot.status = SLOT_COMPLETED
    db.session.commit()
    return slot


def complete_examination(exam, examiner):
    """Complete all of an examiner's slots for an examination at once.

    When the examination is closed and every slot (of all examiners) is
    completed, the examination itself becomes completed. Returns that flag.
    """
    slots = ExaminationSlot.query.filter(
        ExaminationSlot.examination_id == exam.id,
        ExaminationSlot.examiner_id == examiner.id,
        ExaminationSlot.status != SLOT_CANCELLED,
    ).all()
    if not slots:
        raise ApiError("You have no slots for this examination.", 409)
    open_slots = [s for s in slots if s.status != SLOT_COMPLETED]
    if not open_slots:
        raise ApiError("Your part of this examination is already completed.", 409)
    not_started = sum(1 for s in open_slots if not slot_has_started(s))
    if not_started:
        raise ApiError(f"{not_started} of your slot(s) have not taken place yet.", 409)
    pending = Booking.query.filter(
        Booking.slot_id.in_([s.id for s in open_slots]),
        Booking.status != BOOKING_CANCELLED,
        Booking.status != BOOKING_COMPLETED,
    ).count()
    if pending:
        raise ApiError(f"{pending} booked student(s) still need a submitted evaluation.", 409)

    for slot in open_slots:
        slot.status = SLOT_COMPLETED
    db.session.flush()
    remaining = ExaminationSlot.query.filter(
        ExaminationSlot.examination_id == exam.id,
        ExaminationSlot.status.notin_(CLOSED_SLOT_STATUSES),
    ).count()
    exam_completed = exam.status == "closed" and remaining == 0
    if exam_completed:
        exam.status = "completed"
    db.session.commit()
    return exam_completed


def reassign_slot(slot, examiner):
    """Admin: hand a slot (and its booked students) to another examiner."""
    if examiner is None or examiner.role != ROLE_EXAMINER:
        raise field_error("examiner_id", "Choose an examiner.")
    if not examiner.is_active:
        raise field_error("examiner_id", "That examiner's account is deactivated.")
    if examiner.id == slot.examiner_id:
        raise field_error("examiner_id", "This slot already belongs to that examiner.")
    if slot.status in CLOSED_SLOT_STATUSES:
        raise ApiError(f"{slot.status.capitalize()} slots cannot be reassigned.", 409)
    if not is_assigned(slot.examination, examiner):
        raise field_error("examiner_id", "Assign that examiner to this examination first.")
    evaluated = (
        Evaluation.query.join(Booking, Evaluation.booking_id == Booking.id)
        .filter(Booking.slot_id == slot.id)
        .count()
    )
    if evaluated:
        raise ApiError("Evaluation has started in this slot, so its examiner cannot change.", 409)
    overlap = find_overlap(examiner.id, slot.exam_date, slot.start_time, slot.end_time, exclude_id=slot.id)
    if overlap is not None:
        raise field_error("examiner_id", overlap_message(overlap, "the examiner's"))
    slot.examiner_id = examiner.id
    slot.updated_at = utcnow()
    commit_or_error("Could not reassign the slot")
    return slot


def usable_examiner(user):
    return user is not None and user.role == ROLE_EXAMINER and user.is_active

