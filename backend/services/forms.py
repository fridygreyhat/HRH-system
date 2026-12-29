"""Cadre form templates, server-side totals and frozen review snapshots."""
from decimal import Decimal
from collections import defaultdict
from datetime import timedelta

from fastapi.encoders import jsonable_encoder
from sqlalchemy.orm import Session

from ..core.period_dates import pay_month_of, pay_month_range
from ..models import (
    Cadre,
    CadreFormField,
    CommunityArea,
    District,
    Facility,
    PayPeriod,
    Region,
    Staff,
    StaffAssignment,
    Ward,
    WorkLog,
    WorkLogEntry,
    WorkLogMeasure,
)
from .activities import ACTIVITIES, CASCADES
from .work_hours import day_hours_violation, hour_limits, hours_text
from .activity_catalog import catalog_for_log, log_fields
from ..core.settings import get_setting


def cadre_fields(db: Session, cadre_id: int, include_inactive: bool = False) -> list[CadreFormField]:
    query = db.query(CadreFormField).filter(CadreFormField.cadre_id == cadre_id)
    if not include_inactive:
        query = query.filter(CadreFormField.is_active.is_(True))
    return query.order_by(CadreFormField.sort_order, CadreFormField.id).all()


def field_out(f: CadreFormField) -> dict:
    # Fields read from an activity snapshot may lack a Swahili label or an order; show them as recorded.
    return {"key": f.key, "label_en": f.label_en, "label_sw": getattr(f, "label_sw", None),
            "field_type": getattr(f, "field_type", None), "sort_order": getattr(f, "sort_order", 0),
            "is_active": getattr(f, "is_active", True)}


def cadre_out(db: Session, cadre: Cadre, include_inactive: bool = False) -> dict:
    return {
        "id": cadre.id,
        "code": cadre.code,
        "name": cadre.name,
        "form_title": cadre.form_title,
        "hours_mode": cadre.hours_mode,
        "uses_facility_geofence": cadre.uses_facility_geofence,
        # Compatibility field: historical configuration must not reinstate the retired step.
        "requires_facility_endorsement": False,
        "technical_reviewer_title": cadre.technical_reviewer_title,
        "uses_section": cadre.uses_section,
        "occupation_options": cadre.occupation_options,
        "is_active": cadre.is_active,
        "fields": [field_out(f) for f in cadre_fields(db, cadre.id, include_inactive)],
        "activities": ACTIVITIES.get(cadre.code, []),
    }


def log_cadre_out(db: Session, log: WorkLog) -> dict:
    result = cadre_out(db, db.get(Cadre, log.cadre_id))
    if log.workflow_version >= 2:
        result["activities"] = catalog_for_log(db, log)
        result["fields"] = [field_out(field) for field in log_fields(db, log)]
    return result


def _name(db: Session, model, id_):
    row = db.get(model, id_) if id_ else None
    return row.name if row else None


def assignment_out(db: Session, a: StaffAssignment | None) -> dict | None:
    if not a:
        return None
    return {
        "id": a.id,
        # ids let forms (e.g. a rotation) start from the current placement
        "region_id": a.region_id,
        "district_id": a.district_id,
        "ward_id": a.ward_id,
        "facility_id": a.facility_id,
        "community_area_id": a.community_area_id,
        "region": _name(db, Region, a.region_id),
        "district": _name(db, District, a.district_id),
        "ward": _name(db, Ward, a.ward_id),
        "facility": _name(db, Facility, a.facility_id),
        "community_area": _name(db, CommunityArea, a.community_area_id),
        "section": a.section,
        "organization_id": a.organization_id,
        "start_date": a.start_date,
        "end_date": a.end_date,
    }


def entries_with_measures(db: Session, log_id: int) -> list[tuple[WorkLogEntry, dict[str, Decimal]]]:
    entries = db.query(WorkLogEntry).filter(WorkLogEntry.work_log_id == log_id).order_by(WorkLogEntry.entry_date).all()
    measures: dict[int, dict[str, Decimal]] = {e.id: {} for e in entries}
    if entries:
        for m in db.query(WorkLogMeasure).filter(WorkLogMeasure.entry_id.in_(measures)):
            measures[m.entry_id][m.field_key] = m.value
    return [(e, measures[e.id]) for e in entries]


def totals(db: Session, log: WorkLog) -> dict:
    everything = entries_with_measures(db, log.id)
    rows = [(e, m) for e, m in everything if not e.leave_type]  # leave days are not days worked
    measure_totals: dict[str, Decimal] = {f.key: Decimal(0) for f in cadre_fields(db, log.cadre_id)}
    for _, measures in rows:
        for key, value in measures.items():
            measure_totals[key] = measure_totals.get(key, Decimal(0)) + value
    for entry, _ in rows:
        for service in (entry.activity_snapshot or {}).get("additional_services", []):
            for key, value in service["measures"].items():
                number = Decimal(int(value)) if isinstance(value, bool) else Decimal(str(value))
                measure_totals[key] = measure_totals.get(key, Decimal(0)) + number
    return {
        "days": len(rows),
        "hours": sum((e.hours_worked for e, _ in rows), Decimal(0)),
        "measures": measure_totals,
        "leave_days": leave_counts(e for e, _ in everything),
    }


def leave_counts(entries) -> dict:
    """Leave days by type, e.g. {"SICK": 2, "MATERNITY": 0, "PATERNITY": 0}."""
    from .leave import LEAVE_TYPES
    counts = {key: 0 for key in LEAVE_TYPES}
    for entry in entries:
        if entry.leave_type in counts:
            counts[entry.leave_type] += 1
    return counts


def build_snapshot(db: Session, log: WorkLog) -> dict:
    """Everything the provider confirms: header, every daily entry and the server-computed totals."""
    staff = db.get(Staff, log.staff_id)
    period = db.get(PayPeriod, log.period_id)
    cadre = db.get(Cadre, log.cadre_id)
    return jsonable_encoder({
        "work_log_id": log.id,
        "version": log.version,
        "staff": {"id": staff.id, "name": staff.legal_name, "salary_scale": staff.salary_scale},
        "cadre": cadre.code,
        "occupation": log.occupation,
        "occupation_other": log.occupation_other,
        "section": log.section,
        "assignment": assignment_out(db, db.get(StaffAssignment, log.assignment_id)),
        "period": {"start": str(period.start_date), "end": str(period.end_date), "label": period.period_label},
        "period_comment": log.period_comment,
        "entries": [
            {
                "date": str(e.entry_date),
                "activity_key": e.activity_key,
                "activity_snapshot": e.activity_snapshot,
                "activity_location": e.activity_location,
                "start_time": e.start_time.isoformat() if e.start_time else None,
                "end_time": e.end_time.isoformat() if e.end_time else None,
                "hours": str(e.hours_worked),
                **({"leave_type": e.leave_type} if e.leave_type else {}),
                "evidence": e.evidence_text,
                "comment": e.comment,
                "location_status": e.location_status,
                "measures": {k: str(v) for k, v in m.items()},
            }
            for e, m in entries_with_measures(db, log.id)
        ],
        "totals": {k: (str(v) if not isinstance(v, dict) else {kk: str(vv) for kk, vv in v.items()}) for k, v in totals(db, log).items()},
    })


def review_summary(db: Session, log: WorkLog, current=None) -> dict:
    """Monthly totals and non-blocking flags for implausible measure funnels/hours."""
    rows = entries_with_measures(db, log.id)
    totals_by_key = totals(db, log)["measures"]
    limits = hour_limits(db, log.work_type)
    weekly_max = limits["weekly_hours"]
    period = db.get(PayPeriod, log.period_id)
    from ..core.period_dates import period_date_error
    date_error = period_date_error(period.start_date, period.end_date)
    if date_error:
        return {
            "metrics": {key: str(value) for key, value in totals_by_key.items()},
            "months": monthly_provider_totals(db, log, current),
            "anomalies": [{
                "code": "INVALID_PAY_PERIOD",
                "message": f"{date_error} Recorded dates: {period.start_date.isoformat()} to {period.end_date.isoformat()}. Contact an administrator to correct the period before approval.",
            }],
            "limits": {**{key: str(value) for key, value in limits.items()}, "sunday_allowed": False,
                       "backdate_grace_hours": get_setting(db, "backdate_grace_hours")},
        }
    week_start = period.start_date - timedelta(days=period.start_date.weekday())
    week_end = period.end_date + timedelta(days=6 - period.end_date.weekday())
    week_hours: dict[object, Decimal] = defaultdict(Decimal)
    day_hours: dict[object, Decimal] = defaultdict(Decimal)
    history = (
        db.query(WorkLogEntry.entry_date, WorkLogEntry.hours_worked)
        .join(WorkLog, WorkLog.id == WorkLogEntry.work_log_id)
        .join(PayPeriod, PayPeriod.id == WorkLog.period_id)
        .filter(WorkLog.staff_id == log.staff_id, WorkLog.work_type == log.work_type, WorkLog.status != "CANCELLED", PayPeriod.status != "ARCHIVED",
                WorkLogEntry.entry_date >= week_start, WorkLogEntry.entry_date <= week_end)
        .all()
    )
    for day, hours in history:
        day_hours[day] += Decimal(hours)
        monday = day - timedelta(days=day.weekday())
        if day.weekday() < 5:
            week_hours[monday] += Decimal(hours)

    anomalies = []
    fields = {f.key: f.label_en for f in log_fields(db, log)}
    for entry, measures in rows:
        if entry.leave_type:  # a leave day has no hours to check
            continue
        violation = day_hours_violation(entry.entry_date, day_hours[entry.entry_date], limits)
        if violation:
            anomalies.append(violation)
        monday = entry.entry_date - timedelta(days=entry.entry_date.weekday())
        if entry.entry_date.weekday() < 5 and week_hours[monday] > weekly_max:
            anomalies.append({"date": str(entry.entry_date), "code": "WEEKLY_HOURS", "message": f"{hours_text(week_hours[monday])} Monday–Friday hours exceeds the {hours_text(weekly_max)}-hour weekday-week limit; Saturday clinics are separate."})
        cascade = (entry.activity_snapshot or {}).get("cascade_pairs", CASCADES.get(entry.activity_key, []))
        for lower, upper, description in cascade:
            if lower in measures and upper in measures and measures[lower] > measures[upper]:
                anomalies.append({
                    "date": str(entry.entry_date), "code": "CASCADE",
                    "message": f"{fields.get(lower, lower)} exceeds {fields.get(upper, upper)}. {description}.",
                })
    months = monthly_provider_totals(db, log, current)
    for month in months:
        anomalies.extend(month["anomalies"])
    if log.status != "DRAFT":  # while the month is being filled in, the provider's progress card says this instead
        from .service_targets import progress
        anomalies.extend({"code": "SERVICE_MINIMUM_DAYS", "message": f"{row['service']}: {row['days']} of {row['min_days']} minimum days this month."}
                         for row in progress(db, log) if row["left"])
    return {
        "metrics": {key: str(value) for key, value in totals_by_key.items()},
        "months": months,
        "anomalies": anomalies,
        "limits": {**{key: str(value) for key, value in limits.items()}, "sunday_allowed": False, "backdate_grace_hours": get_setting(db, "backdate_grace_hours")},
    }


def monthly_provider_totals(db: Session, log: WorkLog, current=None) -> list[dict]:
    """Pay-month totals for this work type, including weekly pay periods."""
    from .scope import worklog_visibility
    from ..core.period_dates import period_date_error

    period = db.get(PayPeriod, log.period_id)
    invalid_period = period_date_error(period.start_date, period.end_date) is not None
    start = pay_month_range(pay_month_of(period.start_date))[0]
    end = pay_month_range(pay_month_of(period.end_date))[1]
    query = (
        db.query(WorkLogEntry).join(WorkLog, WorkLog.id == WorkLogEntry.work_log_id)
        .filter(WorkLog.staff_id == log.staff_id, WorkLog.work_type == log.work_type)
    )
    if current is not None:
        query = query.filter(worklog_visibility(current))
    if invalid_period:
        # Historical bad dates must not expand into thousands of empty months,
        # or accidentally aggregate this person's entire work history.
        query = query.filter(WorkLog.id == log.id)
    else:
        query = query.filter(WorkLogEntry.entry_date >= start, WorkLogEntry.entry_date <= end)
    entries = query.all()
    by_id = {entry.id: entry for entry in entries}
    activity_rules = {entry.activity_key: (entry.activity_snapshot or {}).get("cascade_pairs", CASCADES.get(entry.activity_key, [])) for entry in entries}
    measures = db.query(WorkLogMeasure).filter(WorkLogMeasure.entry_id.in_(by_id)).all() if by_id else []
    months = {}
    cursor = end
    while not invalid_period and cursor >= start:
        months[pay_month_of(cursor)] = {"dates": set(), "hours": Decimal(0), "metrics": defaultdict(Decimal), "activities": defaultdict(lambda: defaultdict(Decimal))}
        cursor = pay_month_range(pay_month_of(cursor))[0] - timedelta(days=1)
    for entry in entries:
        if entry.leave_type:  # leave is not a day worked
            continue
        month = months.setdefault(pay_month_of(entry.entry_date), {
            "dates": set(), "hours": Decimal(0), "metrics": defaultdict(Decimal),
            "activities": defaultdict(lambda: defaultdict(Decimal)),
        })
        month["dates"].add(entry.entry_date)
        month["hours"] += entry.hours_worked
        for service in (entry.activity_snapshot or {}).get("additional_services", []):
            key = service["activity"]["key"]
            activity_rules[key] = service["activity"].get("cascade_pairs", [])
            for field, value in service["measures"].items():
                number = Decimal(int(value)) if isinstance(value, bool) else Decimal(str(value))
                month["metrics"][field] += number
                month["activities"][key][field] += number
    for measure in measures:
        entry = by_id[measure.entry_id]
        month = months[pay_month_of(entry.entry_date)]
        month["metrics"][measure.field_key] += measure.value
        month["activities"][entry.activity_key][measure.field_key] += measure.value
    result = []
    for month_key, month in sorted(months.items()):
        anomalies = []
        for activity_key, values in month["activities"].items():
            for lower, upper, description in activity_rules.get(activity_key, []):
                if lower in values and upper in values and values[lower] > values[upper]:
                    anomalies.append({"date": None, "code": "MONTHLY_CASCADE", "message": f"{month_key}: {description}."})
        result.append({
            "month": month_key, "days": len(month["dates"]), "hours": str(month["hours"]),
            "metrics": {key: str(value) for key, value in month["metrics"].items()},
            "anomalies": anomalies,
        })
    return result
