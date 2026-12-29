import re
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core import audit as system_audit, config
from ...core.roles import CSO_FINANCE, FHI360_FINANCE, PROVIDER, REGIONAL_FINANCE
from ...core.security import CurrentUser, get_current_user, require_roles
from ...core.serialize import to_dict
from ...core.settings import get_setting
from ...core.timeutil import TZ, local_today
from ...db.session import get_db
from ...models import (
    Cadre,
    Facility,
    PaymentClaim,
    PayPeriod,
    Section,
    Staff,
    Region,
    StaffAssignment,
    User,
    WorkLog,
    WorkLogAudit,
    WorkLogEndorsement,
    WorkLogEntry,
    WorkLogMeasure,
    WorkLogVersion,
    utcnow,
)
from ...services import claims as claims_service
from ...core.amount_access import sees_amounts, strip_activity
from ...core.audit_access import visible_audit
from ...services import notifications
from ...services import ctc_own_work, print_batch, public_holidays, service_targets
from ...services import worklog_workflow as wf
from ...services.forms import assignment_out, cadre_fields, cadre_out, entries_with_measures, review_summary, totals
from ...services.activities import activity_fields, activity_for
from ...services.work_hours import day_hours_violation, hour_limits, hours_text
from ...services.activity_catalog import resolve_activity, log_fields
from ...services.forms import log_cadre_out
from ...core import workflow_policy
from ...services import finance_gate
from ...services import staff_registry as reg
from ...services.geo import LOCATION_EXCEPTIONS, location_status
from ...services.otp import dev_code, issue_otp, verify_otp
from ...services.scope import assignment_for_period, can_see_gps, worklog_visibility
from ...services.backdate_access import active_access, provider_access

router = APIRouter()

# Long digit runs look like patient/client IDs or phone numbers, which must not go into work-log evidence.
ID_PATTERN = re.compile(r"\d{8,}")


class WorkLogCreate(BaseModel):
    period_id: int
    work_type: str = Field(default="SERVICES", pattern="^(SERVICES|PAYROLL)$")


class HeaderIn(BaseModel):
    occupation: Optional[str] = None
    occupation_other: Optional[str] = Field(default=None, max_length=100)
    section: Optional[str] = None
    period_comment: Optional[str] = Field(default=None, max_length=2000)


class AdditionalServiceIn(BaseModel):
    activity_key: str = Field(min_length=1, max_length=80)
    activity_location: Optional[str] = Field(default=None, max_length=255)
    measures: dict[str, Union[bool, int, float]] = {}


class EntryIn(BaseModel):
    activity_key: str = Field(min_length=1, max_length=80)
    activity_location: Optional[str] = Field(default=None, max_length=255)
    start_time: Optional[time] = None
    end_time: Optional[time] = None
    hours_worked: Optional[Decimal] = Field(default=None, gt=0, le=24, allow_inf_nan=False)
    evidence_text: Optional[str] = Field(default=None, max_length=2000)
    comment: Optional[str] = Field(default=None, max_length=1000)
    measures: dict[str, Union[bool, int, float]] = {}
    additional_services: list[AdditionalServiceIn] = Field(default_factory=list, max_length=30)
    gps_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    gps_lon: Optional[float] = Field(default=None, ge=-180, le=180)
    gps_accuracy_m: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)


class ActionIn(BaseModel):
    comment: Optional[str] = Field(default=None, max_length=2000)
    expected_version: Optional[int] = None
    # When the reviewer's screen loaded the timesheet. Content changes only after a recall and a new submission, which
    # changes this time, so a reviewer never approves numbers they did not see.
    expected_submitted_at: Optional[datetime] = None
    review_confirmed: bool = False
    review_type: Optional[str] = None
    category_id: Optional[int] = None
    funding_source_id: Optional[int] = Field(default=None, gt=0)
    expected_review_token: Optional[str] = Field(default=None, min_length=1, max_length=64)
    target_payor_id: Optional[int] = Field(default=None, gt=0)
    central_reviewer_id: Optional[int] = Field(default=None, gt=0)
    # Field-level correction flags for returns: [{"entry_date": "2026-08-03", "field": "clients_screened", "note": "..."}]
    flags: list[dict] = []
    # Submission only
    attest: bool = False
    gps_lat: Optional[float] = Field(default=None, ge=-90, le=90)
    gps_lon: Optional[float] = Field(default=None, ge=-180, le=180)
    gps_accuracy_m: Optional[float] = Field(default=None, ge=0)


class OTPIn(BaseModel):
    code: Optional[str] = Field(default=None, min_length=4, max_length=8)  # not needed while provider_otp_required is off


def _get_log(db: Session, current: CurrentUser, log_id: int, lock: bool = False) -> WorkLog:
    query = db.query(WorkLog).filter(WorkLog.id == log_id, worklog_visibility(current, include_archived=True))
    log = (query.with_for_update(of=WorkLog) if lock else query).first()
    if not log:
        raise HTTPException(status_code=404, detail="Work log not found")
    return log


def _closed_draft(db: Session, log: WorkLog) -> bool:
    """A draft whose pay period has closed: its figures stand. Returned and rejected logs stay correctable."""
    return log.status == wf.DRAFT and db.get(PayPeriod, log.period_id).status == "CLOSED"


def _editable_log(db: Session, current: CurrentUser, log_id: int) -> WorkLog:
    log = _get_log(db, current, log_id, lock=True)
    if current.staff_id != log.staff_id:
        raise HTTPException(status_code=403, detail="Only the provider who owns this work log can edit it")
    staff = db.get(Staff, log.staff_id)
    if staff.status != "ACTIVE" and staff.employment_end_date and staff.employment_end_date < local_today():
        raise HTTPException(status_code=403, detail="This staff member has left, so this work log can no longer be edited.")
    if db.get(PayPeriod, log.period_id).status == "ARCHIVED":
        raise HTTPException(409, "Archived work is read-only. Start a work log in the replacement period.")
    if log.status not in wf.EDITABLE_STATUSES:
        raise HTTPException(status_code=409, detail=f"The work log is locked in status {log.status}. Corrections need a return or reopen.")
    if _closed_draft(db, log):
        raise HTTPException(status_code=409, detail="This pay period is closed, so the draft can no longer be edited. You can still submit it, or ask an administrator to reopen the period.")
    return log


def _summary(db: Session, log: WorkLog) -> dict:
    staff = db.get(Staff, log.staff_id)
    t = totals(db, log)
    assignment = db.get(StaffAssignment, log.assignment_id)
    facility = db.get(Facility, assignment.facility_id) if assignment.facility_id else None
    hours_pending = (utcnow() - log.status_changed_at).total_seconds() / 3600
    reminder_after = get_setting(db, "reminder_after_hours")
    return {
        **to_dict(log, exclude=("submit_gps_lat", "submit_gps_lon", "submit_gps_accuracy_m", "finance_timesheet_approved_by")),
        "staff_name": staff.legal_name,
        "cadre_code": db.get(Cadre, log.cadre_id).code,
        "facility_name": facility.name if facility else None,
        "region_id": assignment.region_id,
        "region_name": db.get(Region, assignment.region_id).name,
        "period_label": wf.period_label(db.get(PayPeriod, log.period_id)),
        "entry_count": t["days"],
        "total_hours": t["hours"],
        "hours_in_status": round(hours_pending, 1),
        "reminder_after_hours": reminder_after,
        "is_overdue": log.status in wf.STAGE_OWNER and hours_pending >= reminder_after,
    }


SALARY_VIEWERS = (REGIONAL_FINANCE, FHI360_FINANCE, CSO_FINANCE)


def payroll_pay(db, log, staff, period, current):
    """What a Payroll timesheet means in pay: the monthly salary of the provider's scale, paid by the CSO.

    Only Finance sees the amount. CTC, Technical, RM and the provider approve or read the timesheet without it,
    so the amount is never sent to them."""
    if log.work_type != "PAYROLL":
        return None
    if not (current.unrestricted or current.has_any(*SALARY_VIEWERS)):
        from ...services.salary_amounts import payroll_scale
        return {"amount_visible": False, "salary_scale": payroll_scale(db.get(Cadre, log.cadre_id).code, staff.salary_scale) or None}
    from ...core.period_dates import pay_month_of
    from ...services.salary_amounts import amounts_for, components_for, payroll_scale
    month = pay_month_of(period.end_date)
    scale = payroll_scale(db.get(Cadre, log.cadre_id).code, staff.salary_scale)  # a CHW: the CHW package
    amount = amounts_for(db, month).get(scale) if scale else None
    return {"amount_visible": True, "month": month, "salary_scale": scale or None,
            "monthly_salary": str(amount) if amount is not None else None, "currency": "TZS",
            "components": components_for(db, month).get(scale) if amount is not None else None}


def _detail(db: Session, current: CurrentUser, log: WorkLog) -> dict:
    staff = db.get(Staff, log.staff_id)
    period = db.get(PayPeriod, log.period_id)
    show_gps = can_see_gps(db, current, log.staff_id, log.assignment_id)
    entries = []
    for e, measures in entries_with_measures(db, log.id):
        row = to_dict(e, exclude=() if show_gps else ("gps_lat", "gps_lon", "gps_accuracy_m"))
        row["measures"] = measures
        row["location_exception"] = e.location_status in LOCATION_EXCEPTIONS
        entries.append(row)
    audit_rows = (
        db.query(WorkLogAudit, User.full_name)
        .outerjoin(User, User.id == WorkLogAudit.actor_id)
        .filter(WorkLogAudit.work_log_id == log.id)
        .order_by(WorkLogAudit.timestamp, WorkLogAudit.id)
        .all()
    )
    endorsements = (
        db.query(WorkLogEndorsement, User.full_name)
        .join(User, User.id == WorkLogEndorsement.actor_id)
        .filter(WorkLogEndorsement.work_log_id == log.id)
        .all()
    )
    actions = wf.available_actions(db, current, log)
    owner = current.staff_id == log.staff_id
    feedback = next(((row, name) for row, name in reversed(audit_rows)
                     if row.new_status == log.status and row.action in
                     {"return", "return_to_reviewer", "reopen", "decline", "reject"}), None)
    result = {
        **_summary(db, log),
        "staff": {"id": staff.id, "name": staff.legal_name, "first_name": staff.first_name, "middle_name": staff.middle_name,
                  "last_name": staff.last_name, "salary_scale": staff.salary_scale},
        "cadre": log_cadre_out(db, log),
        "financial_preview": finance_gate.preview(db, log) if log.workflow_version >= 2 and log.work_type != "PAYROLL" else None,
        "payroll_pay": payroll_pay(db, log, staff, period, current),
        "assignment": assignment_out(db, db.get(StaffAssignment, log.assignment_id)),
        "period": {**to_dict(period), "holidays": public_holidays.for_period(db, period)},
        "service_targets": service_targets.progress(db, log),
        "backdate_access": provider_access(db, log.staff_id),
        "ctc_own_work": ctc_own_work.for_log(db, log),
        "entries": entries,
        "totals": totals(db, log),
        "review_summary": review_summary(db, log, current),
        "location_exception_count": sum(1 for e in entries if e["location_exception"]),
        "gps_visible": show_gps,
        "audit": visible_audit(current, audit_rows, to_dict),
        "review_feedback": [
            {**{key: getattr(row, key) for key in ("action", "old_status", "new_status", "comment")},
             "actor_name": name, "details": {"flags": (row.details or {}).get("flags", [])}}
            for row, name in ([feedback] if feedback else [])
        ],
        "endorsements": [{**to_dict(e), "actor_name": name} for e, name in endorsements],
        "versions": [{"version": v.version, "created_at": v.created_at} for v in db.query(WorkLogVersion).filter(WorkLogVersion.work_log_id == log.id).order_by(WorkLogVersion.version)],
        "available_actions": actions,
        "can_edit": owner and log.status in wf.EDITABLE_STATUSES and period.status != "ARCHIVED" and not _closed_draft(db, log),
        "awaiting_my_otp": owner and log.status == wf.PENDING_OTP,
        "dev_otp": dev_code(log.id) if owner and log.status == wf.PENDING_OTP else None,
        "claims": [{"id": c.id, "status": c.status, "payment_status": c.payment_status,
                    "amount": c.amount, "currency": c.currency, "category_id": c.category_id}
                   for c in db.query(PaymentClaim).filter(PaymentClaim.work_log_id == log.id)],
    }
    if not sees_amounts(current, log):
        # The CTC In-Charge confirms the work happened; what the provider is paid is for Finance only.
        result["finance_snapshot"] = None
        result["financial_preview"] = None
        result["claims"] = [{**claim, "amount": None, "currency": None} for claim in result["claims"]]
        for row in result["entries"]:
            row["activity_snapshot"] = strip_activity(row.get("activity_snapshot"))
    result["amount_visible"] = sees_amounts(current, log)
    _record_review_open(db, current, log, actions)
    return result


def _record_review_open(db: Session, current: CurrentUser, log: WorkLog, actions: list[str]) -> None:
    """First time a reviewer opens a log they can act on at this stage/version (review-open timestamp)."""
    if not actions or current.staff_id == log.staff_id:
        return
    seen = db.query(WorkLogAudit).filter(
        WorkLogAudit.work_log_id == log.id, WorkLogAudit.actor_id == current.id, WorkLogAudit.action == "opened",
        WorkLogAudit.version == log.version, WorkLogAudit.new_status == log.status,
    ).count()
    if not seen:
        wf.audit(db, current, log, "opened", None, log.status)
        db.commit()


@router.get("/statuses")
def statuses():
    return {"statuses": wf.ALL_STATUSES}


@router.get("/regions")
def worklog_regions(db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    """The regions of the logs this user can see, for reviewers who cover more than one."""
    rows = (db.query(Region.id, Region.name).join(StaffAssignment, StaffAssignment.region_id == Region.id)
            .join(WorkLog, WorkLog.assignment_id == StaffAssignment.id).filter(worklog_visibility(current))
            .distinct().order_by(Region.name))
    return [{"id": row.id, "name": row.name} for row in rows]


@router.get("/cadres")
def worklog_cadres(db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    """The cadres of the logs this user can see, so each reviewer can look at one cadre at a time."""
    rows = (db.query(Cadre.code, Cadre.name).join(WorkLog, WorkLog.cadre_id == Cadre.id)
            .filter(worklog_visibility(current)).distinct().order_by(Cadre.name))
    return [{"code": row.code, "name": row.name} for row in rows]


def _list_query(db: Session, current: CurrentUser, queue: bool = False, mine: bool = False, status: Optional[str] = None,
                period_id: Optional[int] = None, region_id: Optional[int] = None, cadre: Optional[str] = None,
                work_type: Optional[str] = None):
    """The review list's filters, shared with batch printing so a printout holds exactly what the list shows."""
    query = db.query(WorkLog).filter(worklog_visibility(current))
    if mine:
        query = query.filter(WorkLog.staff_id == current.staff_id)
    if queue:
        condition = wf.queue_condition(current)
        if condition is None:
            return None
        query = query.filter(condition)
    if status:
        query = query.filter(WorkLog.status == status)
    if period_id:
        query = query.filter(WorkLog.period_id == period_id)
    if work_type:
        query = query.filter(WorkLog.work_type == work_type)
    if region_id:
        query = query.filter(WorkLog.assignment_id.in_(select(StaffAssignment.id).where(StaffAssignment.region_id == region_id)))
    if cadre:
        query = query.join(Cadre, Cadre.id == WorkLog.cadre_id).filter(Cadre.code == cadre)
    return query


@router.get("")
def list_worklogs(
    queue: bool = False,
    mine: bool = False,
    status: Optional[str] = None,
    period_id: Optional[int] = None,
    region_id: Optional[int] = None,
    cadre: Optional[str] = None,
    work_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current: CurrentUser = Depends(get_current_user),
):
    """`queue=true`: logs waiting on one of my reviewer roles within that role's scope (never my own)."""
    query = _list_query(db, current, queue, mine, status, period_id, region_id, cadre, work_type)
    if query is None:
        return []
    order = WorkLog.status_changed_at.asc() if queue else WorkLog.updated_at.desc()
    return [_without_amounts(current, log, _summary(db, log)) for log in query.order_by(order).limit(500).all()]


def _without_amounts(current: CurrentUser, log: WorkLog, row: dict) -> dict:
    """A summary as this user may see it: the CTC In-Charge gets no Services amount (see core.amount_access)."""
    if not sees_amounts(current, log):
        row["finance_snapshot"] = None
    row["amount_visible"] = sees_amounts(current, log)
    return row


@router.get("/print")
def print_worklogs(
    month: str = Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    queue: bool = False,
    status: Optional[str] = None,
    period_id: Optional[int] = None,
    region_id: Optional[int] = None,
    cadre: Optional[str] = None,
    work_type: Optional[str] = None,
    db: Session = Depends(get_db),
    current: CurrentUser = Depends(get_current_user),
):
    """Every timesheet in a review list for one pay month, in one request, for printing as a set."""
    query = _list_query(db, current, queue, False, status, period_id, region_id, cadre, work_type)
    logs = query.limit(print_batch.LIMIT + 1).all() if query is not None else []
    if len(logs) > print_batch.LIMIT:
        raise HTTPException(422, f"More than {print_batch.LIMIT} timesheets match. Choose a region, cadre or status to print fewer at once.")
    result = print_batch.build(db, current, logs, month)
    system_audit.record(db, current, "work_log", None, "print_batch",
                        after={"month": month, "work_log_ids": [log["id"] for log in result["logs"]]})
    db.commit()
    return result


@router.post("", status_code=201)
def create_worklog(body: WorkLogCreate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(PROVIDER))):
    staff = current.staff
    if not staff or staff.status != "ACTIVE":
        raise HTTPException(status_code=403, detail="Your account is not linked to an active staff record")
    period = db.query(PayPeriod).filter_by(id=body.period_id).with_for_update().first()
    if not period:
        raise HTTPException(status_code=404, detail="Pay period not found")
    if period.status != "OPEN":
        raise HTTPException(status_code=409, detail="This pay period is closed")
    if period.start_date > local_today():
        raise HTTPException(status_code=422, detail="This pay period has not started yet")
    version = workflow_policy.NEW_RECORD_WORKFLOW_VERSION
    kind = body.work_type if version >= 2 else "LEGACY"
    if kind == "PAYROLL" and reg.services_only(db, staff):
        raise HTTPException(422, "Government facility staff are paid for Services only. Record your work as Services.")
    existing = db.query(WorkLog).filter(WorkLog.staff_id == staff.id, WorkLog.period_id == period.id,
                                      WorkLog.work_type.in_([kind, "LEGACY"])).first()
    if existing and existing.status == wf.CANCELLED:
        # One record per month: a cancelled one comes back as a draft rather than blocking the month for good.
        existing.status, existing.status_changed_at, existing.attested_at, existing.submitted_at = wf.DRAFT, utcnow(), None, None
        wf.audit(db, current, existing, "restart", PROVIDER, wf.CANCELLED)
        db.commit()
        return _detail(db, current, existing)
    if existing:
        raise HTTPException(status_code=409, detail=f"You already have work log #{existing.id} for this period")
    assignment = assignment_for_period(db, staff.id, period)
    if not assignment:
        raise HTTPException(status_code=422, detail="You have no assignment covering this period. Contact your administrator.")
    ctc_own_work.permission_for(db, staff, assignment, staff.cadre_id)  # a CTC In-Charge needs Technical's permission
    if period.region_id is None and db.query(PayPeriod.id).filter(
        PayPeriod.region_id == assignment.region_id,
        PayPeriod.start_date <= period.end_date, PayPeriod.end_date >= period.start_date,
    ).first():
        raise HTTPException(409, "Your region has its own pay-period schedule for these dates; choose that schedule instead")
    overlapping_log = db.query(WorkLog.id).join(PayPeriod, PayPeriod.id == WorkLog.period_id).filter(
        PayPeriod.status != "ARCHIVED").join(
        WorkLogEntry, WorkLogEntry.work_log_id == WorkLog.id,
    ).filter(
        WorkLog.staff_id == staff.id, WorkLog.work_type.in_([kind, "LEGACY"]),
        PayPeriod.start_date <= period.end_date, PayPeriod.end_date >= period.start_date,
        WorkLogEntry.entry_date >= period.start_date, WorkLogEntry.entry_date <= period.end_date,
        WorkLog.status != wf.CANCELLED,
    ).first()
    if overlapping_log:
        raise HTTPException(409, "You already have work recorded for these dates; open your existing record instead")

    log = WorkLog(
        staff_id=staff.id,
        period_id=period.id,
        assignment_id=assignment.id,
        cadre_id=staff.cadre_id,
        workflow_version=version,
        work_type=kind,
        occupation=staff.occupation,
        occupation_other=staff.occupation_other,
        section=assignment.section,
        status=wf.DRAFT,
    )
    db.add(log)
    db.flush()
    wf.audit(db, current, log, "create", PROVIDER, None)
    db.commit()
    return _detail(db, current, log)


@router.get("/{log_id}")
def get_worklog(log_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    return _detail(db, current, _get_log(db, current, log_id))


@router.get("/{log_id}/versions/{version}")
def get_version(log_id: int, version: int, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _get_log(db, current, log_id)
    row = db.query(WorkLogVersion).filter(WorkLogVersion.work_log_id == log.id, WorkLogVersion.version == version).first()
    if not row:
        raise HTTPException(status_code=404, detail="Version not found")
    snapshot = row.snapshot
    if not sees_amounts(current, log) and isinstance(snapshot, dict):
        snapshot = {**snapshot, "entries": [{**entry, "activity_snapshot": strip_activity(entry.get("activity_snapshot"))}
                                            for entry in snapshot.get("entries") or []]}
    return {"version": row.version, "created_at": row.created_at, "snapshot": snapshot}


@router.put("/{log_id}")
def update_header(log_id: int, body: HeaderIn, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _editable_log(db, current, log_id)
    cadre = db.get(Cadre, log.cadre_id)
    if body.occupation is not None:
        options = cadre.occupation_options or []
        # A position recorded before the list changed may stay on its own timesheet.
        if options and body.occupation not in options and body.occupation != log.occupation:
            raise HTTPException(status_code=422, detail=f"Occupation must be one of {options}")
        if body.occupation.lower().startswith("other") and not (body.occupation_other or "").strip():
            raise HTTPException(status_code=422, detail="Specify the occupation")
    if body.section is not None:
        if not cadre.uses_section:
            raise HTTPException(status_code=422, detail="This cadre's form has no section")
        if not db.get(Section, body.section):
            raise HTTPException(status_code=422, detail="Unknown section")
    before = {k: getattr(log, k) for k in body.model_fields_set}
    for key in body.model_fields_set:
        setattr(log, key, getattr(body, key))
    log.attested_at = None
    wf.audit(db, current, log, "edit_header", PROVIDER, log.status, details={"before": before, "after": body.model_dump(exclude_unset=True)})
    db.commit()
    return _detail(db, current, log)


@router.put("/{log_id}/entries/{entry_date}")
def upsert_entry(log_id: int, entry_date: date, body: EntryIn, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _editable_log(db, current, log_id)
    period = db.get(PayPeriod, log.period_id)
    cadre = db.get(Cadre, log.cadre_id)
    requires_entry_gps = cadre.code in {"CHW", "HCP", "DATA_CLERK"}
    if requires_entry_gps and any(value is None for value in (body.gps_lat, body.gps_lon, body.gps_accuracy_m)):
        raise HTTPException(status_code=422, detail="Capture your current location before saving this day. Latitude, longitude and location accuracy are required.")
    if not (period.start_date <= entry_date <= period.end_date):
        raise HTTPException(status_code=422, detail=f"{entry_date} is outside the period {period.start_date} – {period.end_date}")
    if entry_date > local_today():
        raise HTTPException(status_code=422, detail=f"{entry_date} is in the future")
    entry = db.query(WorkLogEntry).filter(WorkLogEntry.work_log_id == log.id, WorkLogEntry.entry_date == entry_date).first()
    if entry and entry.leave_type:
        from ...services.leave import LEAVE_TYPES
        raise HTTPException(409, f"{entry_date} is recorded as {LEAVE_TYPES[entry.leave_type]['en'].lower()}. Remove the leave day first to record work on it.")
    activity = resolve_activity(db, log, body.activity_key, entry_date, entry)
    from ...services.daily_services import validate_additional
    additional = validate_additional(db, log, entry_date, body.activity_key, body.additional_services, entry)
    if log.work_type == "SERVICES" and (not entry or entry.activity_key != body.activity_key) and activity.get("rate_value") is not None and activity.get("unit_type") != "PER_DAY":
        raise HTTPException(422, "Revise this service to a fixed daily amount before recording new work.")
    if additional:
        activity = {**activity, "additional_services": additional, "payment_policy": "HIGHEST_FIXED_PER_DAY"}
    elif entry and log.work_type == "SERVICES":
        activity = {key: value for key, value in activity.items() if key != "additional_services"}
    from ...services.activity_catalog import time_only
    # A time-only Payroll day is the hours worked that day (no start or end time), whatever the cadre's usual entry.
    direct_hours = time_only(db, log) or cadre.hours_mode == "DIRECT" or activity.get("hours_input", False)
    backdate_hours = int(get_setting(db, "backdate_grace_hours"))
    earliest_allowed = datetime.now(TZ) - timedelta(hours=backdate_hours)
    # Timed activities use their completion time. Date-only CHW entries use
    # local end-of-day. Corrections to a previously recorded day are not a new
    # backdated entry and remain possible after a review return.
    completion_time = body.end_time if not direct_hours and body.end_time else time.max
    completed_at = datetime.combine(entry_date, completion_time, tzinfo=TZ)
    # Serialize edits by the staff member so concurrent submissions cannot
    # each pass the daily/weekly cap using the same remaining hours.
    db.query(Staff).filter(Staff.id == log.staff_id).with_for_update().one()
    late_access = None
    # Work sent back after the period closed must still be completable, or the provider can never put it right.
    corrected = log.status in {wf.RETURNED, wf.REJECTED}
    if not entry and period.status != "OPEN" and not corrected:
        raise HTTPException(status_code=409, detail="This reporting period is closed.")
    if get_setting(db, "backdate_restriction_enabled") and not entry and completed_at < earliest_allowed:
        if period.status != "OPEN":
            raise HTTPException(status_code=409, detail="This reporting period is closed; a backdated permission cannot reopen it.")
        late_access = active_access(db, log.staff_id, entry_date, log.assignment_id)
        if not late_access:
            raise HTTPException(status_code=422, detail=f"New timesheet entries are limited to {backdate_hours} hours after work completion. Ask your Technical Officer to unlock this missed date.")
    if cadre.code not in {"HCP", "CHW", "DATA_CLERK"} and len((body.evidence_text or "").strip()) < 3:
        raise HTTPException(status_code=422, detail="Evidence must contain at least 3 characters")
    if ID_PATTERN.search(body.evidence_text or "") or (body.comment and ID_PATTERN.search(body.comment)):
        raise HTTPException(status_code=422, detail="Evidence looks like it contains an ID or phone number. Do not record patient or client identifiers.")

    if direct_hours:
        if body.hours_worked is None:
            raise HTTPException(status_code=422, detail="Hours worked is required")
        hours, start, end = body.hours_worked.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), None, None
        if hours <= 0:
            raise HTTPException(422, "Work duration must be greater than zero.")
    else:
        if not (body.start_time and body.end_time):
            raise HTTPException(status_code=422, detail="Start and end time are required")
        start_dt, end_dt = datetime.combine(entry_date, body.start_time), datetime.combine(entry_date, body.end_time)
        if end_dt <= start_dt:
            raise HTTPException(status_code=422, detail="End time must be after start time (same day)")
        # Decimal division avoids binary floating-point error; six decimals
        # keep minute totals accurate across a full month.
        hours = (Decimal(str((end_dt - start_dt).total_seconds())) / Decimal(3600)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        start, end = body.start_time, body.end_time

    fields = {f.key: f for f in log_fields(db, log)}
    if not activity:
        raise HTTPException(status_code=422, detail=f"Select a valid activity for the {cadre.code} form.")
    requires_location = activity.get("requires_location", body.activity_key == "secondary_facility")
    if requires_location and not (body.activity_location or "").strip():
        raise HTTPException(status_code=422, detail="Enter the name of the secondary facility.")
    if not requires_location and body.activity_location:
        raise HTTPException(status_code=422, detail="A secondary-facility name is only valid for that activity.")
    allowed_fields = set(activity["fields"])
    if cadre.code in {"HCP", "CHW", "DATA_CLERK"} and (log.workflow_version >= 2 or log.work_type == "PAYROLL"):
        missing = set(activity.get("required_fields", [])) - set(body.measures)
        if missing:
            raise HTTPException(status_code=422, detail=f"Complete all selected cascade indicators (enter zero for none): {sorted(missing)}")
    unknown = set(body.measures) - set(fields)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Not on the {cadre.code} form: {sorted(unknown)}")
    unlinked = set(body.measures) - allowed_fields
    if unlinked:
        raise HTTPException(status_code=422, detail=f"Measures are not part of the selected activity: {sorted(unlinked)}")
    values: dict[str, Decimal] = {}
    for key, raw in body.measures.items():
        if fields[key].field_type == "BOOLEAN":
            if not isinstance(raw, bool):
                raise HTTPException(status_code=422, detail=f"{fields[key].label_en} must be Yes or No")
            values[key] = Decimal(int(raw))
        else:
            if isinstance(raw, bool) or not 0 <= raw <= 10000 or raw != int(raw):  # the range check also refuses NaN and Infinity
                raise HTTPException(status_code=422, detail=f"{fields[key].label_en} must be a whole number between 0 and 10000")
            values[key] = Decimal(int(raw))

    limits = hour_limits(db, log.work_type)
    week_start = entry_date - timedelta(days=entry_date.weekday())
    week_end = week_start + timedelta(days=6)
    existing_hours = (
        db.query(WorkLogEntry)
        .join(WorkLog, WorkLog.id == WorkLogEntry.work_log_id)
        .join(PayPeriod, PayPeriod.id == WorkLog.period_id)
        .filter(WorkLog.staff_id == log.staff_id, WorkLog.work_type == log.work_type, WorkLog.status != wf.CANCELLED, PayPeriod.status != "ARCHIVED",
                WorkLogEntry.entry_date >= week_start, WorkLogEntry.entry_date <= week_end)
        .all()
    )
    daily_total = sum(
        (Decimal(row.hours_worked) for row in existing_hours if row.entry_date == entry_date and (not entry or row.id != entry.id)),
        hours,
    )
    violation = day_hours_violation(entry_date, daily_total, limits)
    if violation:
        raise HTTPException(status_code=422, detail=violation["message"])
    weekly_total = sum(
        (Decimal(row.hours_worked) for row in existing_hours if row.entry_date.weekday() < 5 and (not entry or row.id != entry.id)),
        hours if entry_date.weekday() < 5 else Decimal(0),
    )
    if entry_date.weekday() < 5 and weekly_total > limits["weekly_hours"]:
        raise HTTPException(status_code=422, detail=f"Weekday hours may not exceed {hours_text(limits['weekly_hours'])} from Monday through Friday; Saturday clinics are separate (this entry would total {hours_text(weekly_total)}).")

    capture = requires_entry_gps or "ENTRY" in get_setting(db, "gps_capture_events")
    lat, lon = (body.gps_lat, body.gps_lon) if capture else (None, None)
    assignment = db.get(StaffAssignment, log.assignment_id)
    facility = db.get(Facility, assignment.facility_id) if assignment.facility_id else None

    before = None
    if entry:
        before = {**to_dict(entry, exclude=("gps_lat", "gps_lon")), "measures": {m.field_key: m.value for m in db.query(WorkLogMeasure).filter(WorkLogMeasure.entry_id == entry.id)}}
        db.query(WorkLogMeasure).filter(WorkLogMeasure.entry_id == entry.id).delete()
    else:
        entry = WorkLogEntry(work_log_id=log.id, entry_date=entry_date)
        db.add(entry)
    entry.activity_key = body.activity_key
    entry.activity_location = (body.activity_location or "").strip() or None
    if log.workflow_version >= 2:
        entry.activity_snapshot = jsonable_encoder(activity)
    entry.start_time, entry.end_time, entry.hours_worked = start, end, hours
    # Hidden provider inputs must not erase text recorded on an older entry.
    if cadre.code not in {"HCP", "CHW", "DATA_CLERK"} or "evidence_text" in body.model_fields_set:
        entry.evidence_text = (body.evidence_text or "").strip()
    elif entry.evidence_text is None:
        entry.evidence_text = ""
    if cadre.code not in {"HCP", "CHW", "DATA_CLERK"} or "comment" in body.model_fields_set:
        entry.comment = (body.comment or "").strip() or None
    if capture:
        entry.gps_lat, entry.gps_lon, entry.gps_accuracy_m = lat, lon, body.gps_accuracy_m if lat is not None else None
        entry.gps_captured_at = utcnow() if lat is not None else None
        entry.location_status = location_status(cadre.uses_facility_geofence, facility, lat, lon)
    db.flush()
    for key, value in values.items():
        db.add(WorkLogMeasure(entry_id=entry.id, field_key=key, value=value))
    log.attested_at = None  # content changed: the provider must attest again on submission
    after = {"date": entry_date, "hours": hours, "measures": values, "evidence": entry.evidence_text}
    wf.audit(db, current, log, "edit_entry", PROVIDER, log.status,
             details={"before": before, "after": after,
                      **({"backdate_access_id": late_access.id} if late_access else {})})
    db.commit()
    return _detail(db, current, log)


class LeaveIn(BaseModel):
    leave_type: str = Field(min_length=1, max_length=20)
    start_date: date
    end_date: date
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/{log_id}/leave")
def record_leave(log_id: int, body: LeaveIn, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    """Sick, maternity or paternity leave from one day to another, as in Odoo: each working day in between becomes a leave day."""
    from ...services import leave
    log = _editable_log(db, current, log_id)
    period = db.get(PayPeriod, log.period_id)
    if period.status != "OPEN" and log.status not in {wf.RETURNED, wf.REJECTED}:
        raise HTTPException(status_code=409, detail="This reporting period is closed.")
    if body.note and ID_PATTERN.search(body.note):
        raise HTTPException(422, "The description looks like it contains an ID or phone number. Leave it out.")
    db.query(Staff).filter(Staff.id == log.staff_id).with_for_update().one()
    days = leave.record(db, log, body.leave_type, body.start_date, body.end_date, body.note)
    log.attested_at = None  # content changed: the provider must attest again on submission
    wf.audit(db, current, log, "record_leave", PROVIDER, log.status,
             details={"leave_type": body.leave_type, "from": body.start_date, "to": body.end_date, "days": days})
    db.commit()
    return _detail(db, current, log)


@router.delete("/{log_id}/entries/{entry_date}")
def delete_entry(log_id: int, entry_date: date, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _editable_log(db, current, log_id)
    entry = db.query(WorkLogEntry).filter(WorkLogEntry.work_log_id == log.id, WorkLogEntry.entry_date == entry_date).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    db.delete(entry)
    log.attested_at = None
    wf.audit(db, current, log, "delete_entry", PROVIDER, log.status, details={"date": entry_date})
    db.commit()
    return _detail(db, current, log)


def _send_otp(db: Session, log: WorkLog) -> dict:
    staff = db.get(Staff, log.staff_id)
    code = issue_otp(db, log)
    db.commit()  # the challenge exists before the code leaves the building
    outbox = notifications.send_protected_now(
        db,
        "WORKLOG_OTP",
        db.get(User, staff.user_id) if staff.user_id else None,
        staff.verified_phone,
        secret_keys=("code",),
        code=code,
        period=wf.period_label(db.get(PayPeriod, log.period_id)),
        minutes=get_setting(db, "otp_ttl_minutes"),
    )
    db.commit()
    result = {"sms_status": outbox.status}
    if config.EXPOSE_DEV_OTP:
        result["dev_otp"] = code
    return result


@router.post("/{log_id}/actions/{action}")
def perform_action(log_id: int, action: str, body: ActionIn = ActionIn(), db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    if action in wf.INTERNAL_ACTIONS:
        raise HTTPException(status_code=400, detail="Use the OTP confirmation endpoint")
    log = _get_log(db, current, log_id, lock=True)
    if body.expected_submitted_at is not None and log.submitted_at != body.expected_submitted_at:
        raise HTTPException(409, "The provider changed and resubmitted this timesheet after you opened it. Reload it and review again.")
    if log.workflow_version >= 2 and action not in {"submit", "cancel", "decline", "recall"}:
        # Authorization is checked first, so an unauthorized caller cannot probe
        # validation details or bypass queue-specific confirmation.
        reason = wf.check_action(db, current, log, action)
        if reason:
            raise HTTPException(403, reason)
        if not body.review_confirmed or body.review_type != log.work_type:
            raise HTTPException(422, "Confirm review of this log's Services or Payroll queue before acting")
    if action == "facility_endorse":
        if body.expected_version is not None and body.expected_version != log.version:
            raise HTTPException(status_code=409, detail="This work log changed since you opened it")
        wf.record_facility_endorsement(db, current, log, body.comment)
        db.commit()
        return _detail(db, current, log)

    details = {"flags": body.flags} if body.flags else {}
    if log.workflow_version >= 2:
        details.update(review_confirmed=body.review_confirmed, review_type=body.review_type, category_id=body.category_id,
                       funding_source_id=body.funding_source_id,
                       expected_review_token=body.expected_review_token,
                       target_payor_id=body.target_payor_id, central_reviewer_id=body.central_reviewer_id)
    if action == "submit":
        if not body.attest:
            raise HTTPException(status_code=422, detail="Confirm that the entries are true and complete before submitting")
        if current.staff_id == log.staff_id and log.status in wf.EDITABLE_STATUSES:
            if get_setting(db, "gps_required_on_submit") and (body.gps_lat is None or body.gps_lon is None):
                raise HTTPException(status_code=422, detail="Your location is needed to submit. Turn on location (GPS) for this site and try again.")
            log.attested_at = utcnow()
            if (get_setting(db, "gps_required_on_submit") or "SUBMIT" in get_setting(db, "gps_capture_events")) and body.gps_lat is not None:
                log.submit_gps_lat, log.submit_gps_lon, log.submit_gps_accuracy_m = body.gps_lat, body.gps_lon, body.gps_accuracy_m
    wf.transition(db, current, log, action, body.comment, details, body.expected_version)
    db.commit()
    otp = _send_otp(db, log) if log.status == wf.PENDING_OTP else None
    return {**_detail(db, current, log), "otp": otp}


@router.get("/{log_id}/estimate")
def estimate(log_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    """Estimated payout from active approved rates. Not an approved amount: the claim decides what is paid."""
    log = _get_log(db, current, log_id)
    if log.work_type == "PAYROLL":
        return {"lines": [], "totals": [], "exceptions": [], "report_only": True}
    if not sees_amounts(current, log):
        return {"lines": [], "totals": [], "exceptions": [], "amount_hidden": True}
    if log.workflow_version >= 2:
        amount = finance_gate.preview(db, log)
        return {"lines": [{"category": log.work_type, "component": line["activity"], **line} for line in amount["lines"]],
                "totals": [{"currency": amount["currency"], "amount": amount["total"]}] if amount["currency"] else [], "exceptions": amount["exceptions"]}
    return claims_service.estimate_for_work_log(db, log)


@router.post("/{log_id}/otp/resend")
def resend_otp(log_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _get_log(db, current, log_id, lock=True)
    if log.status != wf.PENDING_OTP:
        raise HTTPException(status_code=409, detail="This work log is not awaiting confirmation")
    if current.staff_id != log.staff_id:
        raise HTTPException(status_code=403, detail="Only the provider can request a new code")
    wf.audit(db, current, log, "otp_resend", PROVIDER, log.status)
    return _send_otp(db, log)


@router.post("/{log_id}/otp/confirm")
def confirm_otp(log_id: int, body: OTPIn, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    log = _get_log(db, current, log_id, lock=True)
    reason = wf.check_action(db, current, log, "confirm_otp")
    if reason:
        raise HTTPException(status_code=403, detail=reason)
    if not get_setting(db, "provider_otp_required"):
        # Logs verified before the code was switched off: the provider confirms without one.
        wf.transition(db, current, log, "confirm_otp", f"Provider confirmed version {log.version} (SMS code not required)")
        db.commit()
        return _detail(db, current, log)
    if not body.code:
        raise HTTPException(status_code=422, detail="Enter the confirmation code from the SMS")
    try:
        verify_otp(db, log, body.code)
    except HTTPException:
        wf.audit(db, current, log, "otp_failed", PROVIDER, log.status)
        db.commit()
        raise
    wf.transition(db, current, log, "confirm_otp", f"Provider confirmed version {log.version} by SMS code")
    db.commit()
    return _detail(db, current, log)
