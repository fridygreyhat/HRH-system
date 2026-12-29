"""CSO-owned payroll exports are read-only instructions for external payment."""
import csv
import io
from decimal import Decimal
from typing import Literal

from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...core import audit as system_audit
from ...core.roles import CSO_FINANCE
from ...core.security import CurrentUser, require_roles
from ...core.serialize import to_dict
from ...db.session import get_db
from ...models import BudgetLine, Organization, PayPeriod, PaymentClaim, Staff, StaffAssignment
from ...services import batches as bt, budgets as bg, payments as pay
from ...services import claims as cl, payment_forms, salary_timesheets as timesheets
from ...services import monthly_report_approval as monthly_reports
from ...services import payroll_payments
from ...core.settings import get_setting
from ...services.provider_payment_details import details
from ...services.scope import claim_visibility
from .provider_payment_details import private_response

router = APIRouter(dependencies=[Depends(private_response)])


def organization(db, current, cso_id):
    org = db.query(Organization).filter(
        Organization.id == cso_id, Organization.id.in_(current.scope_values("organization_id")),
        Organization.type == "CSO", Organization.is_active.is_(True),
    ).first()
    if org is None:
        raise HTTPException(404, "Assigned CSO not found")
    return org


@router.get("/organizations")
def organizations(db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    return [{"id": org.id, "name": org.name} for org in db.query(Organization).filter(
        Organization.id.in_(current.scope_values("organization_id")),
        Organization.type == "CSO", Organization.is_active.is_(True),
    ).order_by(Organization.name)]


@router.get("/pay-periods")
def periods(db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    from ...services.v22_scope import regions_for
    # CSO accounts usually carry only their organization, so include the regions it is linked to.
    regions = regions_for(current) | monthly_reports.cso_regions(db, current)
    return [to_dict(period) for period in db.query(PayPeriod).filter(
        PayPeriod.status != "ARCHIVED",
        or_(PayPeriod.region_id.is_(None), PayPeriod.region_id.in_(regions)),
    ).order_by(PayPeriod.start_date.desc(), PayPeriod.id.desc())]


def scoped_claims(db, current, cso_id):
    return db.query(PaymentClaim).filter(
        PaymentClaim.executor_org_id == cso_id, claim_visibility(current), bt.finance_claim_condition(current),
    )


@router.get("/payroll-status")
def payroll_status(db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    """Which recent Payroll months Regional Finance has sent to this CSO, and which still wait for its signature."""
    return monthly_reports.cso_payroll_status(db, current)


@router.get("/dashboard/{cso_id}")
def dashboard(cso_id: int, db: Session = Depends(get_db),
              current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    org = organization(db, current, cso_id)
    from .budgets import _visibility
    lines = db.query(BudgetLine).filter(BudgetLine.organization_id == org.id, _visibility(current)).all()
    currencies = {}
    for line in lines:
        total = currencies.setdefault(line.currency, {
            "currency": line.currency, "allocated_amount": Decimal(0), "estimated_amount": Decimal(0),
            "committed_amount": Decimal(0), "spent_amount": Decimal(0), "available_amount": Decimal(0),
        })
        for key in ("allocated_amount", "committed_amount", "spent_amount"):
            total[key] += getattr(line, key)
        total["available_amount"] += bg.available(line)
        if total["estimated_amount"] is not None:
            total["estimated_amount"] = (total["estimated_amount"] + line.estimated_amount
                                         if line.estimated_amount is not None else None)
    pending = scoped_claims(db, current, org.id).filter(
        PaymentClaim.status.in_((cl.READY, cl.EXPORTED, cl.HANDED_OFF)),
        PaymentClaim.payment_status.notin_(("PAID", "RECONCILED")),
    ).all()
    return {
        "organization_id": org.id, "organization_name": org.name,
        "currencies": list(currencies.values()),
        "pending_payroll_count": sum(c.work_type == "PAYROLL" or c.route_code == "B" for c in pending),
        "pending_community_count": sum(c.route_code == "C" for c in pending),
    }


MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"
Setting = Literal["Facility", "Community"]
# Payroll is paid in two lists: SALARY (HCP and Data Clerk, bank) and CHW (allowance, mobile wallet); none means both.
PayGroup = Literal["SALARY", "CHW"]


def file_kind(pay_group, default):
    return "chw-allowance" if pay_group == "CHW" else default


@router.get("/salary-timesheets")
def salary_timesheets(cso_id: int, month: str = Query(pattern=MONTH), region_id: int | None = Query(default=None, gt=0),
                      setting: Setting | None = None, pay_group: PayGroup | None = None, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    result = timesheets.signed(db, current, organization(db, current, cso_id), month, region_id, setting, pay_group)
    result["providers"] = [{key: p[key] for key in timesheets.SCREEN_FIELDS} for p in result["providers"]]
    # Once the CSO records a salary as paid (with its proof), the list it received shows it as paid.
    paid = payroll_payments.paid_by_staff(db, month, [p["staff_id"] for p in result["providers"]])
    for provider in result["providers"]:
        amount = paid.get(provider["staff_id"], Decimal(0))
        provider["paid_amount"] = str(amount)
        provider["payment_status"] = payroll_payments.payment_status(provider["monthly_salary"], amount)
    result["totals"]["paid_providers"] = len({p["staff_id"] for p in result["providers"] if p["payment_status"] == "PAID"})
    return result


@router.get("/salary-timesheets/export")
def export_salary_timesheets(cso_id: int, month: str = Query(pattern=MONTH), region_id: int | None = Query(default=None, gt=0),
                             setting: Setting | None = None, pay_group: PayGroup | None = None, format: Literal["csv", "pdf"] = "csv",
                             db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    org = organization(db, current, cso_id)
    result = timesheets.signed(db, current, org, month, region_id, setting, pay_group)
    if not result["providers"]:
        raise HTTPException(404, "No signed Payroll timesheets are available for this month.")
    if format == "pdf" and len(result["providers"]) > timesheets.MAX_PDF_PROVIDERS:
        # One page per provider: thousands of pages take minutes and too much memory. The CSV has everyone.
        raise HTTPException(422, f"This PDF would have {len(result['providers']):,} timesheet pages. Choose a region, or "
                                 f"Facility or Community, to keep it under {timesheets.MAX_PDF_PROVIDERS:,} providers. "
                                 "The CSV and the payment form include everyone.")
    payload = timesheets.csv_file(result) if format == "csv" else timesheets.pdf_file(result)
    system_audit.record(db, current, "organization", org.id, "download_salary_timesheets",
                        after={"month": month, "region_id": region_id, "work_setting": setting, "pay_group": pay_group, "format": format, "bank_details": True,
                               "salaries": {p["staff_id"]: p["monthly_salary"] for p in result["providers"]}})
    db.commit()
    return Response(payload, media_type="text/csv; charset=utf-8" if format == "csv" else "application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{file_kind(pay_group, 'salary')}-timesheets-{month}-cso-{org.id}.{format}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def masked(account):
    """The screen shows the last four digits; the full number is only in the downloaded, audited file."""
    account = str(account or "")
    return ("•••• " + account[-4:]) if len(account) > 4 else account


@router.get("/payment-form")
def payment_form(cso_id: int, month: str = Query(pattern=MONTH), region_id: int | None = Query(default=None, gt=0),
                 setting: Setting | None = None, pay_group: PayGroup | None = None, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    """The signed Payroll as the payment form: one row per person, salary and bank."""
    form = payment_forms.payroll_form(timesheets.signed(db, current, organization(db, current, cso_id), month, region_id, setting, pay_group))
    for row in form["rows"]:
        row["bank_account_number"] = masked(row["bank_account_number"])
    return form


@router.get("/payment-form/export")
def export_payment_form(cso_id: int, month: str = Query(pattern=MONTH), region_id: int | None = Query(default=None, gt=0),
                        setting: Setting | None = None, pay_group: PayGroup | None = None, format: Literal["pdf", "xlsx"] = "pdf",
                        db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    org = organization(db, current, cso_id)
    form = payment_forms.payroll_form(timesheets.signed(db, current, org, month, region_id, setting, pay_group))
    if not form["rows"]:
        raise HTTPException(404, "No signed Payroll is available for this month. Regional Finance signs the Payroll report first.")
    payload = payment_forms.pdf_file(form) if format == "pdf" else payment_forms.xlsx_file(form)
    system_audit.record(db, current, "organization", org.id, "download_payment_form",
                        after={"month": month, "region_id": region_id, "work_setting": setting, "pay_group": pay_group, "format": format, "bank_details": True,
                               "rows": len(form["rows"]), "totals": form["totals"]})
    db.commit()
    media = "application/pdf" if format == "pdf" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(payload, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{file_kind(pay_group, 'payroll')}-payment-form-{month}-cso-{org.id}.{format}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def spreadsheet_text(value):
    """Keep user-controlled text from becoming a spreadsheet formula."""
    value = str(value or "")
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r", "\n")) else value


@router.get("/export-payroll")
def export_payroll(cso_id: int, period_id: int, region_id: int | None = None,
                   db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    org = organization(db, current, cso_id)
    if db.get(PayPeriod, period_id) is None:
        raise HTTPException(422, "Choose a valid pay period")
    claims = scoped_claims(db, current, org.id).filter(
        PaymentClaim.period_id == period_id,
        or_(PaymentClaim.work_type == "PAYROLL",
            (PaymentClaim.workflow_version == 1) & (PaymentClaim.route_code == "B")),
        PaymentClaim.status.in_((cl.READY, cl.EXPORTED, cl.HANDED_OFF)),
        PaymentClaim.payment_status.in_(("NOT_STARTED", "PENDING", "FAILED")),
    ).order_by(PaymentClaim.id).all()
    rows = []
    for claim in claims:
        assignment = db.get(StaffAssignment, claim.assignment_id) if claim.assignment_id else None
        if region_id is not None and (assignment is None or assignment.region_id != region_id):
            continue
        if pay.executor_check(current, claim) is not None or pay.payable_check(db, claim) is not None:
            continue
        if pay.paid_total(db, claim.id) > 0:
            continue
        staff = db.get(Staff, claim.staff_id)
        bank = details(staff)
        if not all(bank[key] for key in ("bank_name", "bank_account_number", "bank_branch")):
            raise HTTPException(422, f"Payroll export blocked: provider #{staff.id} must complete bank name, account number and branch")
        rows.append({
            "claim_id": claim.id, "staff_id": staff.id, "provider_name": spreadsheet_text(staff.legal_name),
            "bank_name": spreadsheet_text(bank["bank_name"]), "bank_account_number": bank["bank_account_number"],
            "bank_branch": spreadsheet_text(bank["bank_branch"]),
            "validated_amount": str(claim.amount), "currency": claim.currency,
        })
    if not rows:
        raise HTTPException(422, "No approved, routed and unpaid payroll is available for this CSO and pay period")
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    system_audit.record(db, current, "organization", org.id, "export_payroll",
                        after={"period_id": period_id, "region_id": region_id,
                               "claim_ids": [row["claim_id"] for row in rows], "row_count": len(rows)})
    db.commit()
    return Response(buffer.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="cso-{org.id}-payroll-period-{period_id}.csv"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})



# ---- Salary payments the CSO made for a signed month (reconciled by Central Finance) -------------------------------

@router.get("/salary-payments")
def salary_payments(cso_id: int, month: str = Query(pattern=MONTH), db: Session = Depends(get_db),
                    current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    """Who on the signed salary file is paid, part paid or still due, and every payment recorded this month."""
    org = organization(db, current, cso_id)
    rows = payroll_payments.due(db, current, org, month)
    providers = [{**row, "expected": str(row["expected"]), "paid": str(row["paid"]), "outstanding": str(row["outstanding"])}
                 for row in sorted(rows.values(), key=lambda r: (r["region_name"], r["provider_name"]))]
    return {
        "month": month, "providers": providers, "payments": payroll_payments.listing(db, org, month),
        "totals": {"providers": len(providers), "expected": str(sum((r["expected"] for r in rows.values()), Decimal(0))),
                   "paid": str(sum((min(r["paid"], r["expected"]) for r in rows.values()), Decimal(0))),
                   "outstanding": str(sum((r["outstanding"] for r in rows.values()), Decimal(0))),
                   "unpaid_providers": sum(1 for r in rows.values() if r["outstanding"] > 0)},
        "proof_required": bool(get_setting(db, "payment_requires_proof")),
    }


@router.post("/salary-payments", status_code=201)
def record_salary_payments(
    cso_id: int = Form(...), month: str = Form(..., pattern=MONTH), items: str = Form(..., max_length=200_000),
    payment_date: date = Form(...), payment_reference: str = Form(..., max_length=200),
    payment_method: str = Form("BANK"), status: str = Form("PAID"), proof: UploadFile | None = File(None),
    db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CSO_FINANCE)),
):
    """One bank transfer or schedule (one reference) paying one or more providers on the signed salary file."""
    org = organization(db, current, cso_id)
    created = payroll_payments.record(db, current, org, month, items, payment_date, payment_reference, payment_method,
                                      status, proof if proof is not None and proof.filename else None)
    db.commit()
    return {"recorded": len(created), "payments": [payroll_payments.payment_out(db, p) for p in created]}


class VoidIn(BaseModel):
    cso_id: int
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/salary-payments/{payment_id}/void")
def void_salary_payment(payment_id: int, body: VoidIn, db: Session = Depends(get_db),
                        current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    payment = payroll_payments.void(db, current, organization(db, current, body.cso_id), payment_id, body.reason)
    db.commit()
    return payroll_payments.payment_out(db, payment)


@router.get("/salary-payments/{payment_id}/proof")
def salary_payment_proof(payment_id: int, cso_id: int, db: Session = Depends(get_db),
                         current: CurrentUser = Depends(require_roles(CSO_FINANCE))):
    from ...models import PayrollPayment
    org = organization(db, current, cso_id)
    payment = db.query(PayrollPayment).filter_by(id=payment_id, organization_id=org.id).first()
    if payment is None:
        raise HTTPException(404, "Salary payment not found")
    path = payroll_payments.proof_path(payment)
    system_audit.record(db, current, "payroll_payment", payment.id, "download_proof")
    db.commit()
    return FileResponse(path, media_type=payment.proof_content_type, filename=payment.proof_filename,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})
