"""Work-log approval pipeline — identical order for every cadre:

DRAFT → PENDING_CTC_VERIFICATION (CTC In-Charge/Supervisor verifies; version frozen; OTP sent)
      → PENDING_PROVIDER_OTP_CONFIRMATION (provider confirms the frozen version)
      → PENDING_TECHNICAL_REVIEW (Cluster/Regional Technical Officer endorses)
      → PENDING_RPM_AUTHORIZATION (RPM authorizes) → APPROVED

Returns to the provider make the log editable again; resubmission restarts the whole chain, so every
downstream decision is re-made on the corrected data. Reviewers may also return to the previous stage.
"""
from typing import Optional
from itertools import product

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ..core.roles import CSO_TECHNICAL, FACILITY_IN_CHARGE, PROVIDER, RPM, SUPERVISOR, TECHNICAL_OFFICER, REGIONAL_FINANCE
from ..core.security import CurrentUser
from ..core.settings import get_setting
from ..core.timeutil import local_today
from ..models import (
    Cadre,
    PaymentClaim,
    PayPeriod,
    Staff,
    StaffAssignment,
    User,
    WorkLog,
    WorkLogAudit,
    WorkLogEndorsement,
    WorkLogEntry,
    WorkLogVersion,
    utcnow,
)
from . import notifications
from .forms import build_snapshot, entries_with_measures, review_summary
from .activities import activity_for
from .work_hours import HOUR_POLICY_CODES
from .scope import assignment_in_role_scope, assignments_in_role_scope, users_in_scope_for

DRAFT = "DRAFT"
PENDING_CTC = "PENDING_CTC_VERIFICATION"
PENDING_OTP = "PENDING_PROVIDER_OTP_CONFIRMATION"
PENDING_TECH = "PENDING_TECHNICAL_REVIEW"
PENDING_RPM = "PENDING_RPM_AUTHORIZATION"
APPROVED = "APPROVED"
PENDING_FINANCE = "PENDING_FINANCE_REVIEW"
FINANCE_REVIEWED = "FINANCE_REVIEWED"
ROUTED_FHI360 = "ROUTED_FHI360"
ROUTED_CSO = "ROUTED_CSO"
PAID = "PAID"
RETURNED = "RETURNED_TO_PROVIDER"
REJECTED = "REJECTED"
BUDGET_HOLD = "BUDGET_HOLD"
CANCELLED = "CANCELLED"

ALL_STATUSES = [DRAFT, PENDING_CTC, PENDING_OTP, PENDING_TECH, PENDING_RPM, PENDING_FINANCE, FINANCE_REVIEWED, ROUTED_FHI360, ROUTED_CSO, PAID, APPROVED, RETURNED, REJECTED, BUDGET_HOLD, CANCELLED]
EDITABLE_STATUSES = {DRAFT, RETURNED, REJECTED}
# Stage owner for reminders and queue age reporting
STAGE_OWNER = {PENDING_CTC: SUPERVISOR, PENDING_TECH: TECHNICAL_OFFICER, PENDING_RPM: RPM, PENDING_FINANCE: REGIONAL_FINANCE}

# (current status, action) -> (next status, role that performs it)
TRANSITIONS: dict[tuple[str, str], tuple[str, str]] = {
    (DRAFT, "submit"): (PENDING_CTC, PROVIDER),
    (RETURNED, "submit"): (PENDING_CTC, PROVIDER),
    (REJECTED, "submit"): (PENDING_CTC, PROVIDER),
    # Providers may recall a submission only while it is still waiting for the
    # first review. Entries stay intact so they can correct and resubmit.
    (PENDING_CTC, "recall"): (DRAFT, PROVIDER),
    (DRAFT, "cancel"): (CANCELLED, PROVIDER),
    (RETURNED, "cancel"): (CANCELLED, PROVIDER),
    (REJECTED, "cancel"): (CANCELLED, PROVIDER),
    (PENDING_CTC, "verify"): (PENDING_OTP, SUPERVISOR),
    (PENDING_CTC, "return"): (RETURNED, SUPERVISOR),
    (PENDING_OTP, "confirm_otp"): (PENDING_TECH, PROVIDER),
    (PENDING_OTP, "decline"): (RETURNED, PROVIDER),
    (PENDING_TECH, "endorse"): (PENDING_RPM, TECHNICAL_OFFICER),
    (PENDING_TECH, "return"): (RETURNED, TECHNICAL_OFFICER),
    (PENDING_TECH, "return_to_reviewer"): (PENDING_CTC, TECHNICAL_OFFICER),
    (PENDING_TECH, "reject"): (REJECTED, TECHNICAL_OFFICER),
    (PENDING_RPM, "authorize"): (APPROVED, RPM),
    (PENDING_RPM, "hold"): (BUDGET_HOLD, RPM),
    (PENDING_RPM, "return"): (RETURNED, RPM),
    (PENDING_RPM, "return_to_reviewer"): (PENDING_TECH, RPM),
    (PENDING_RPM, "reject"): (REJECTED, RPM),
    (BUDGET_HOLD, "release"): (PENDING_RPM, RPM),
    (APPROVED, "reopen"): (RETURNED, RPM),
}
COMMENT_REQUIRED = {"return", "return_to_reviewer", "reject", "hold", "release", "reopen", "decline"}
INTERNAL_ACTIONS = {"confirm_otp"}  # has its own endpoint (needs a code)
FINANCE_TIMESHEET_APPROVE = "finance_timesheet_approve"
FACILITY_ENDORSEMENT = "FACILITY_IN_CHARGE"


def acting_role(db: Session, log: WorkLog, role: str) -> str:
    """CTC In-Charge deals with facilities only. With no facility, CSO Technical takes the first step, then FHI360 Technical the second."""
    if role == SUPERVISOR and db.get(StaffAssignment, log.assignment_id).facility_id is None:
        return CSO_TECHNICAL
    return role


def stage_owner(db: Session, log: WorkLog) -> str:
    return acting_role(db, log, STAGE_OWNER[log.status])


def transitions_for(log):
    if getattr(log, "work_type", None) == "PAYROLL":
        # Payroll ends with the last operational approval (RM's, or the technical review's while RM approval is off). It
        # is not a payable claim. Regional Finance then approves each
        # timesheet (or returns it) before signing the region's month and sending it to the CSO.
        return {**{key: value for key, value in TRANSITIONS.items() if key[1] not in {"hold", "release"}},
                (APPROVED, FINANCE_TIMESHEET_APPROVE): (APPROVED, REGIONAL_FINANCE),
                (APPROVED, "return"): (RETURNED, REGIONAL_FINANCE)}
    if log.workflow_version < 2:
        return TRANSITIONS
    return {
        **{key: value for key, value in TRANSITIONS.items() if key != (PENDING_RPM, "hold")},
        (PENDING_RPM, "authorize"): (PENDING_FINANCE, RPM),
        (PENDING_FINANCE, FINANCE_TIMESHEET_APPROVE): (PENDING_FINANCE, REGIONAL_FINANCE),
        (PENDING_FINANCE, "finance_review"): (FINANCE_REVIEWED, REGIONAL_FINANCE),
        (FINANCE_REVIEWED, "finance_review"): (FINANCE_REVIEWED, REGIONAL_FINANCE),
        (PENDING_FINANCE, "return"): (PENDING_TECH, REGIONAL_FINANCE),
        (PENDING_FINANCE, "reject"): (REJECTED, REGIONAL_FINANCE),
        (FINANCE_REVIEWED, "return"): (PENDING_TECH, REGIONAL_FINANCE),
        (FINANCE_REVIEWED, "reject"): (REJECTED, REGIONAL_FINANCE),
        (FINANCE_REVIEWED, "route_fhi360"): (ROUTED_FHI360, REGIONAL_FINANCE),
        (FINANCE_REVIEWED, "route_cso"): (ROUTED_CSO, REGIONAL_FINANCE),
        **({
            (BUDGET_HOLD, "release"): (FINANCE_REVIEWED, REGIONAL_FINANCE),
            (BUDGET_HOLD, "finance_review"): (FINANCE_REVIEWED, REGIONAL_FINANCE),
        } if getattr(log, "finance_snapshot", None) and getattr(log, "approved_at", None) else {}),
        (ROUTED_FHI360, "reopen"): (RETURNED, RPM),
        (ROUTED_CSO, "reopen"): (RETURNED, RPM),
    }


def _owns(current: CurrentUser, log: WorkLog) -> bool:
    return current.staff_id == log.staff_id


def check_action(db: Session, current: CurrentUser, log: WorkLog, action: str) -> Optional[str]:
    """None when allowed, otherwise the reason it is not."""
    period = db.get(PayPeriod, log.period_id)
    if period and period.status == "ARCHIVED":
        return "Cannot change work in an archived pay period. Start a work log in the replacement period."
    if action == "facility_endorse":
        return _check_facility_endorse(db, current, log)
    transition = transitions_for(log).get((log.status, action))
    if not transition:
        return f"Cannot '{action}' a work log in status {log.status}"
    role = acting_role(db, log, transition[1])
    if role not in current.roles:
        return f"Requires the {role} role"
    # A corrupt period may be returned/rejected/reopened for correction, but
    # must not advance at any approval stage (including Regional Finance).
    if action not in {"return", "reject", "reopen", "return_to_reviewer", "recall"}:
        from ..core.period_dates import period_date_error
        period = db.get(PayPeriod, log.period_id)
        date_error = period_date_error(period.start_date, period.end_date)
        if date_error:
            return f"{date_error} Contact an administrator to correct the pay period before approval."
    if role == PROVIDER:
        if not _owns(current, log):
            return "Only the provider who owns this work log can do this"
        period = db.get(PayPeriod, log.period_id)
        # Returned work can come back at any time; only the first submission waits for the month to finish.
        if action == "submit" and log.status == DRAFT and local_today() < period.end_date:
            return f"You can submit on {period.end_date:%d %b %Y}, the last day of this work month."
        return None
    if _owns(current, log):
        return "You cannot review your own work log"
    if not assignment_in_role_scope(db, current, role, log.assignment_id):
        return "This work log is outside your assigned scope"
    if log.workflow_version >= 2 and role in {CSO_TECHNICAL, TECHNICAL_OFFICER, RPM, REGIONAL_FINANCE}:
        from .v22_scope import may_manage
        assignment = db.get(StaffAssignment, log.assignment_id)
        if not may_manage(current, assignment.region_id, log.cadre_id, role=role):
            return "This work log is outside your assigned Region × Cadre"
    if action == FINANCE_TIMESHEET_APPROVE and log.finance_timesheet_approved_at:
        return "Cannot approve this timesheet again: it is already approved"
    if action == "finance_review" and log.status == PENDING_FINANCE and not log.finance_timesheet_approved_at:
        return "Cannot approve the Services payment until the timesheet is approved"
    if action.startswith("route_"):
        expected = "route_fhi360" if log.work_type == "SERVICES" else "route_cso"
        if action != expected:
            return f"{log.work_type} requires {expected}"
    if action == "return_to_reviewer" and log.status == PENDING_TECH and log.ctc_permission_id:
        return "Cannot return to CTC: this is the CTC In-Charge's own timesheet. Return it to the provider instead."
    if action == "reopen" and db.query(PaymentClaim).filter(PaymentClaim.work_log_id == log.id, PaymentClaim.status != "CANCELLED").count():
        return "Cancel the claims linked to this work log before reopening it"
    if action in SIGN_OFFS and role in SIGN_OFF_ROLES:
        earlier = _earlier_sign_off(db, current, log, role)
        if earlier:
            return (f"You already approved this timesheet as {earlier.replace('_', ' ').title()}. "
                    "Each approval step needs a different person.")
    return None


# Approvals that move a timesheet towards payment. Each step must be a different person, even one holding several roles.
SIGN_OFFS = {"verify", "endorse", "authorize", FINANCE_TIMESHEET_APPROVE, "finance_review", "route_fhi360", "route_cso"}
SIGN_OFF_ROLES = {SUPERVISOR, CSO_TECHNICAL, TECHNICAL_OFFICER, RPM, REGIONAL_FINANCE}


def _earlier_sign_off(db: Session, current: CurrentUser, log: WorkLog, role: str) -> Optional[str]:
    """The role in which this person already approved the timesheet since it was last submitted, at another step."""
    submitted = (db.query(WorkLogAudit.id).filter(WorkLogAudit.work_log_id == log.id, WorkLogAudit.action == "submit")
                 .order_by(WorkLogAudit.id.desc()).limit(1).scalar() or 0)
    row = (db.query(WorkLogAudit.actor_role).filter(
        WorkLogAudit.work_log_id == log.id, WorkLogAudit.id > submitted, WorkLogAudit.actor_id == current.id,
        WorkLogAudit.action.in_(SIGN_OFFS), WorkLogAudit.actor_role.in_(SIGN_OFF_ROLES), WorkLogAudit.actor_role != role).first())
    return row[0] if row else None


def _has_facility_endorsement(db: Session, log: WorkLog) -> bool:
    return (
        db.query(WorkLogEndorsement)
        .filter(WorkLogEndorsement.work_log_id == log.id, WorkLogEndorsement.version == log.version, WorkLogEndorsement.kind == FACILITY_ENDORSEMENT)
        .count()
        > 0
    )


def _check_facility_endorse(db: Session, current: CurrentUser, log: WorkLog) -> Optional[str]:
    # Retired workflow step; keep old endorsement rows for historical audit only.
    return "Facility In-Charge endorsement has been removed from the approval workflow"


def available_actions(db: Session, current: CurrentUser, log: WorkLog) -> list[str]:
    actions = [a for (s, a) in transitions_for(log) if s == log.status and a not in INTERNAL_ACTIONS and check_action(db, current, log, a) is None]
    if check_action(db, current, log, "facility_endorse") is None:
        actions.append("facility_endorse")
    return actions


def queue_condition(current: CurrentUser):
    """SQL condition for logs waiting on one of the user's reviewer roles, within that role's scope."""
    conditions = []
    from types import SimpleNamespace
    from .v22_scope import record_condition
    for version, kind in product((1, 2), ("SERVICES", "PAYROLL", "LEGACY")):
        for (status, action), (_, role) in transitions_for(SimpleNamespace(workflow_version=version, work_type=kind)).items():
            if role == PROVIDER or role not in current.roles or action in ("reopen",):
                continue
            scope = assignments_in_role_scope(current, role)
            if scope is not None:
                condition = (WorkLog.workflow_version == version) & (WorkLog.work_type == kind) & (WorkLog.status == status) & WorkLog.assignment_id.in_(scope)
                if version >= 2 and role in {TECHNICAL_OFFICER, RPM, REGIONAL_FINANCE}:
                    condition &= record_condition(current, WorkLog.assignment_id, WorkLog.cadre_id, role=role)
                if kind == "PAYROLL" and status == APPROVED and role == REGIONAL_FINANCE:
                    # Approved Payroll waits on Regional Finance only until they approve it; being able to return it
                    # afterwards does not keep it waiting (it may already be signed, sent and paid by the CSO).
                    condition &= WorkLog.finance_timesheet_approved_at.is_(None)
                conditions.append(condition)
    rm = assignments_in_role_scope(current, RPM)
    if rm is not None:  # nothing else would bring this back: the claim is gone, so RM must reopen the work
        live = select(PaymentClaim.id).where(PaymentClaim.work_log_id == WorkLog.id, PaymentClaim.status != "CANCELLED")
        conditions.append(WorkLog.status.in_((ROUTED_FHI360, ROUTED_CSO)) & WorkLog.assignment_id.in_(rm) & ~exists(live))
    community = assignments_in_role_scope(current, CSO_TECHNICAL)
    if community is not None:
        conditions.append((WorkLog.status == PENDING_CTC) & WorkLog.assignment_id.in_(community)
                          & record_condition(current, WorkLog.assignment_id, WorkLog.cadre_id, role=CSO_TECHNICAL))
    if not conditions:
        return None
    return or_(*conditions) & (WorkLog.staff_id != current.staff_id)


def audit(db: Session, current: Optional[CurrentUser], log: WorkLog, action: str, role: Optional[str], old: Optional[str], comment=None, details=None) -> None:
    db.add(
        WorkLogAudit(
            work_log_id=log.id,
            version=log.version,
            actor_id=current.id if current else None,
            actor_role=role,
            action=action,
            old_status=old,
            new_status=log.status,
            comment=comment,
            details=jsonable_encoder(details) if details is not None else None,
        )
    )


def _clear_finance_timesheet_approval(log: WorkLog) -> None:
    log.finance_timesheet_approved_by = None
    log.finance_timesheet_approved_at = None


def transition(
    db: Session,
    current: CurrentUser,
    log: WorkLog,
    action: str,
    comment: Optional[str] = None,
    details: Optional[dict] = None,
    expected_version: Optional[int] = None,
) -> WorkLog:
    if expected_version is not None and expected_version != log.version:
        raise HTTPException(status_code=409, detail="This work log changed since you opened it. Reload and review again.")
    reason = check_action(db, current, log, action)
    if reason:
        status = 409 if reason.startswith("Cannot") or "endorsement" in reason or "Cancel the claims" in reason else 403
        raise HTTPException(status_code=status, detail=reason)
    if action in COMMENT_REQUIRED and not (comment and comment.strip()):
        raise HTTPException(status_code=422, detail=f"A reason is required to '{action}'")
    own_work = None
    if action == "submit":
        _validate_submission(db, log)
        from . import ctc_own_work
        own_work = ctc_own_work.permission_for(db, db.get(Staff, log.staff_id), db.get(StaffAssignment, log.assignment_id),
                                               log.cadre_id)

    old = log.status
    next_status, role = transitions_for(log)[(old, action)]
    role = acting_role(db, log, role)
    now = utcnow()
    # RM approval switched off: the technical review approves the timesheet, which goes where RM's approval would have
    # sent it (Payroll: approved, for the monthly report; Services: Regional Finance). Older records keep their workflow.
    skip_rm = (action == "endorse" and next_status == PENDING_RPM and log.workflow_version >= 2
               and not get_setting(db, "rm_approval_required"))
    if skip_rm:
        next_status = transitions_for(log)[(PENDING_RPM, "authorize")][0]
        details = {**(details or {}), "rm_approval": "not required"}
    if action == "verify":
        log.version += 1
        log.confirmed_version = None
        db.add(WorkLogVersion(work_log_id=log.id, version=log.version, snapshot=build_snapshot(db, log), created_by=current.id))
        if not get_setting(db, "provider_otp_required"):
            # Provider confirmation is switched off: the CTC-verified version goes straight to technical review.
            next_status = PENDING_TECH
            log.confirmed_version = log.version
            details = {**(details or {}), "provider_confirmation": "not required"}
    if action == "confirm_otp":
        log.confirmed_version = log.version
    if action == "submit":
        log.submitted_at = now
        log.ctc_permission_id = own_work.id if own_work else None
        if own_work:
            # The CTC In-Charge's own timesheet: nobody at the facility may verify it, so Technical reviews it next.
            # The version is frozen here, as CTC verification would, and the provider has just attested it.
            log.version += 1
            log.confirmed_version = log.version
            db.add(WorkLogVersion(work_log_id=log.id, version=log.version, snapshot=build_snapshot(db, log), created_by=current.id))
            next_status = PENDING_TECH
            details = {**(details or {}), "ctc_step": "not required: CTC In-Charge's own timesheet",
                       "ctc_permission_id": own_work.id}
    elif action == "recall":
        log.submitted_at = None
        log.attested_at = None
        log.confirmed_version = None
    log.status = next_status
    if log.workflow_version >= 2:
        from . import finance_gate
        if (action == "authorize" or skip_rm) and next_status == PENDING_FINANCE:
            claim = finance_gate.prepare_after_rpm(db, current, log, role=role)
            details = {**(details or {}), "prepared_claim_id": claim.id if claim else None}
            log.approved_at = now
            _clear_finance_timesheet_approval(log)
        elif action == FINANCE_TIMESHEET_APPROVE:
            log.finance_timesheet_approved_by = current.id
            log.finance_timesheet_approved_at = now
        elif action == "authorize" or skip_rm:  # a resubmitted Payroll timesheet needs Regional Finance's approval again
            _clear_finance_timesheet_approval(log)
        elif action == "finance_review":
            finance_gate.review(db, current, log, (details or {}).get("category_id"),
                                (details or {}).get("funding_source_id"))
        elif action.startswith("route_"):
            details = {**(details or {}), **finance_gate.route(db, current, log, "FHI360" if action == "route_fhi360" else "CSO", (details or {}).get("target_payor_id"), (details or {}).get("expected_review_token"), (details or {}).get("central_reviewer_id"))}
        elif action == "release" and log.finance_snapshot:
            details = {**(details or {}), **finance_gate.route(db, current, log, log.finance_snapshot["channel"], log.finance_snapshot["payor_org_id"], (details or {}).get("expected_review_token"), (details or {}).get("central_reviewer_id"))}
        elif action == "release":
            log.status = PENDING_FINANCE
        elif next_status in {RETURNED, REJECTED} or (role == REGIONAL_FINANCE and action == "return"):
            finance_gate.cancel_pending(db, current, log, comment)
            log.finance_snapshot = None
            log.routed_channel = None
            log.approved_at = None
            _clear_finance_timesheet_approval(log)
    # The first approval keeps the record in the same stage, so its waiting time keeps running.
    if action != FINANCE_TIMESHEET_APPROVE:
        log.status_changed_at = now
    if next_status in {RETURNED, REJECTED}:
        log.confirmed_version = None
    if action != FINANCE_TIMESHEET_APPROVE:  # Regional Finance's approval keeps RM's approval time
        log.approved_at = now if log.status in {APPROVED, ROUTED_FHI360, ROUTED_CSO} else (None if next_status in {RETURNED, REJECTED} else log.approved_at)
    audit(db, current, log, action, role, old, comment, details)
    db.flush()
    _withdraw_signoffs(db, current, log, old)
    _notify(db, log, action, comment)
    return log


def _withdraw_signoffs(db: Session, current: CurrentUser, log: WorkLog, old: str) -> None:
    """A Payroll timesheet that leaves approval (returned, reopened, cancelled) takes back its region's signed month:
    the CSO must not pay from a list that still has this person on it. Regional Finance signs the month again."""
    from ..core.workflow_policy import RM_AUTHORIZED_STATUSES
    if log.work_type != "PAYROLL" or old not in RM_AUTHORIZED_STATUSES or log.status in RM_AUTHORIZED_STATUSES:
        return
    from ..core.period_dates import pay_month_of
    from . import monthly_report_approval as reports
    months = {pay_month_of(day) for (day,) in db.query(WorkLogEntry.entry_date).filter(WorkLogEntry.work_log_id == log.id)}
    if months:
        region = db.get(StaffAssignment, log.assignment_id).region_id
        reports.withdraw_stale_payroll(db, current, region_id=region, months=months, work_log_id=log.id)


def record_facility_endorsement(db: Session, current: CurrentUser, log: WorkLog, comment: Optional[str]) -> None:
    reason = _check_facility_endorse(db, current, log)
    if reason:
        raise HTTPException(status_code=403 if "role" in reason or "scope" in reason or "own" in reason else 409, detail=reason)
    db.add(WorkLogEndorsement(work_log_id=log.id, version=log.version, kind=FACILITY_ENDORSEMENT, actor_id=current.id, comment=comment))
    audit(db, current, log, "facility_endorse", FACILITY_IN_CHARGE, log.status, comment)


def _validate_submission(db: Session, log: WorkLog) -> None:
    if not db.query(WorkLogEntry).filter(WorkLogEntry.work_log_id == log.id).count():
        raise HTTPException(status_code=422, detail="Add at least one daily entry before submitting")
    if not log.attested_at:
        raise HTTPException(status_code=422, detail="Confirm the attestation before submitting")
    cadre = db.get(Cadre, log.cadre_id)
    for entry, measures in entries_with_measures(db, log.id):
        if entry.leave_type:  # sick or maternity leave: no activity on that day
            continue
        activity = entry.activity_snapshot if log.workflow_version >= 2 else activity_for(cadre.code, entry.activity_key)
        if not activity:
            raise HTTPException(status_code=422, detail=f"Select an activity for {entry.entry_date} before submitting.")
        missing = set(activity["required_fields"]) - set(measures) if log.work_type != "PAYROLL" else set()
        if missing:
            raise HTTPException(status_code=422, detail=f"Complete all required indicators for {entry.entry_date}: {', '.join(sorted(missing))}. Enter zero when none were recorded.")
    hour_flags = [flag for flag in review_summary(db, log)["anomalies"] if flag["code"] in HOUR_POLICY_CODES]
    if hour_flags:
        raise HTTPException(status_code=422, detail=hour_flags[0]["message"])


def period_label(period: Optional[PayPeriod]) -> str:
    if not period:
        return ""
    return period.period_label or f"{period.start_date} to {period.end_date}"


REVIEW_ARRIVAL_EVENTS = {"WORKLOG_SUBMITTED", "WORKLOG_RETURNED_TO_REVIEWER", "WORKLOG_CONFIRMED", "WORKLOG_ENDORSED",
                         "WORKLOG_FINANCE_REVIEW"}


def _notify(db: Session, log: WorkLog, action: str, comment: Optional[str]) -> None:
    staff = db.get(Staff, log.staff_id)
    provider_user = db.get(User, staff.user_id) if staff.user_id else None
    assignment = db.get(StaffAssignment, log.assignment_id)
    period = period_label(db.get(PayPeriod, log.period_id))
    related = ("work_log", log.id, log.status)
    ctx = {"provider": staff.legal_name, "period": period, "comment": comment or ""}

    def to_role(role: str, event: str) -> None:
        # Reviewers get one summary SMS of new timesheets from the worker (1,000+ a region); budget holds still go now.
        if event in REVIEW_ARRIVAL_EVENTS and not get_setting(db, "reviewer_sms_each_timesheet"):
            return
        for user in users_in_scope_for(db, role, assignment, cadre_id=log.cadre_id,
                                       strict_cadre=log.workflow_version >= 2 and role in {CSO_TECHNICAL, TECHNICAL_OFFICER, RPM, REGIONAL_FINANCE}):
            notifications.enqueue(db, event, user, None, related=related, **ctx)

    def to_provider(event: str) -> None:
        notifications.enqueue(db, event, provider_user, staff.verified_phone, related=related, **ctx)

    if log.status == PENDING_CTC:
        to_role(acting_role(db, log, SUPERVISOR), "WORKLOG_RETURNED_TO_REVIEWER" if action == "return_to_reviewer" else "WORKLOG_SUBMITTED")
    elif log.status == PENDING_TECH:
        to_role(TECHNICAL_OFFICER, "WORKLOG_RETURNED_TO_REVIEWER" if action in {"return", "return_to_reviewer"} else "WORKLOG_CONFIRMED")
    elif log.status == PENDING_RPM and action == "endorse":
        to_role(RPM, "WORKLOG_ENDORSED")
    elif log.status == PENDING_FINANCE and action != FINANCE_TIMESHEET_APPROVE:
        to_role(REGIONAL_FINANCE, "WORKLOG_FINANCE_REVIEW")
    elif log.status == BUDGET_HOLD and log.workflow_version >= 2:
        to_role(RPM, "WORKLOG_FINANCE_HOLD")
    elif log.status == APPROVED:
        to_provider("WORKLOG_APPROVED")
    elif log.status == RETURNED and action != "decline":
        to_provider("WORKLOG_REOPENED" if action == "reopen" else "WORKLOG_RETURNED")
    elif log.status == REJECTED:
        to_provider("WORKLOG_REJECTED")
