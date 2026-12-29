"""Sick, maternity and paternity leave on a Payroll timesheet, recorded the way Odoo records time off.

The provider picks the leave type, the first and last day and a short description. Every working day in between
(Monday to Saturday, not a public holiday, inside the pay period and not in the future) becomes a leave day on the
timesheet: no hours, activity or location. Leave days are shown and printed apart from the days worked, and the monthly
salary or allowance is not changed by them."""
from datetime import date, timedelta

from fastapi import HTTPException

from ..core.timeutil import local_today
from ..models import PayPeriod, WorkLog, WorkLogEntry, WorkLogMeasure
from . import public_holidays

LEAVE_TYPES = {
    "SICK": {"en": "Sick leave", "sw": "Likizo ya ugonjwa", "short": "SL"},
    "MATERNITY": {"en": "Maternity leave", "sw": "Likizo ya uzazi", "short": "ML"},
    # Tanzania: at least 3 days within 7 days of the child's birth (Employment and Labour Relations Act, s. 34).
    "PATERNITY": {"en": "Paternity leave", "sw": "Likizo ya baba", "short": "PL"},
}
MAX_DAYS = 120  # maternity leave in Tanzania is 84 days, or 100 for more than one child


def leave_dates(db, period: PayPeriod, start: date, end: date) -> list[date]:
    """The working days from start to end that can be leave on this period's timesheet."""
    if end < start:
        raise HTTPException(422, "The last day of leave must be on or after the first day.")
    if (end - start).days + 1 > MAX_DAYS:
        raise HTTPException(422, f"Record at most {MAX_DAYS} days of leave at a time.")
    if start < period.start_date or end > period.end_date:
        raise HTTPException(422, f"Leave on this timesheet must be between {period.start_date} and {period.end_date}. "
                                 "Record leave in another month on that month's timesheet.")
    if end > local_today():
        raise HTTPException(422, "Leave can be recorded up to today. Record the remaining days when they have passed.")
    holidays = {row["date"] for row in public_holidays.between(db, start, end)}
    days, cursor = [], start
    while cursor <= end:
        if cursor.weekday() != 6 and cursor.isoformat() not in holidays:
            days.append(cursor)
        cursor += timedelta(days=1)
    if not days:
        raise HTTPException(422, "These dates have no working day: Sundays and public holidays are not leave days.")
    return days


def record(db, log: WorkLog, leave_type: str, start: date, end: date, note: str | None) -> list[date]:
    """Make each working day from start to end a leave day of this type. A day with work recorded is refused, so work
    is never overwritten; a day already on leave takes the new type and description."""
    if log.work_type != "PAYROLL":
        raise HTTPException(422, "Leave is recorded on the Payroll (or CHW allowance) timesheet only.")
    if leave_type not in LEAVE_TYPES:
        raise HTTPException(422, f"Choose the leave type: {', '.join(t['en'] for t in LEAVE_TYPES.values())}.")
    period = db.get(PayPeriod, log.period_id)
    days = leave_dates(db, period, start, end)
    existing = {row.entry_date: row for row in db.query(WorkLogEntry).filter(
        WorkLogEntry.work_log_id == log.id, WorkLogEntry.entry_date.in_(days))}
    worked = sorted(day for day, row in existing.items() if not row.leave_type)
    if worked:
        shown = ", ".join(day.strftime("%d %b") for day in worked[:5]) + (" and more" if len(worked) > 5 else "")
        raise HTTPException(409, f"Work is already recorded on {shown}. Delete those days first if they were leave.")
    text = (note or "").strip()
    for day in days:
        entry = existing.get(day) or WorkLogEntry(work_log_id=log.id, entry_date=day)
        if entry.id is None:
            db.add(entry)
        entry.leave_type, entry.hours_worked = leave_type, 0
        entry.activity_key = entry.activity_location = entry.activity_snapshot = None
        entry.start_time = entry.end_time = None
        entry.evidence_text, entry.comment = text, None
        entry.gps_lat = entry.gps_lon = entry.gps_accuracy_m = entry.gps_captured_at = None
        entry.location_status = "NOT_CAPTURED"
    db.flush()
    db.query(WorkLogMeasure).filter(WorkLogMeasure.entry_id.in_([e.id for e in existing.values()] or [-1])).delete(
        synchronize_session=False)
    return days
