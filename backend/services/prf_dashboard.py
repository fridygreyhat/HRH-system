"""The PRF dashboard: every PRF Central Finance recorded, how much of it is paid, and the proof that paid it.

Central Finance, Regional Finance and Oversight read the same figures. Each person sees a PRF when at least one of
its claims is in their finance scope, and only the claims in their scope are counted, listed or downloaded.
"""
from collections import defaultdict
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from ..models import (Cadre, Facility, PaymentClaim, PaymentProof, PaymentRecord, PaymentRequestForm,
                      PaymentRequestFormClaim, Region, Staff, StaffAssignment, User, WorkLog)
from . import payments
from .scope import claim_visibility

PAID = ("PAID", "RECONCILED")
AWAITING, PART_PAID, FULLY_PAID = "AWAITING_PROOF", "PART_PAID", "PAID"
MAX_MONTHS = 24


def _months(start: str, end: str) -> list[str]:
    year, month = map(int, start.split("-"))
    last_year, last_month = map(int, end.split("-"))
    if (year, month) > (last_year, last_month):
        raise HTTPException(422, "The first month must not be after the last month.")
    months = []
    while (year, month) <= (last_year, last_month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    if len(months) > MAX_MONTHS:
        raise HTTPException(422, f"Choose at most {MAX_MONTHS} months.")
    return months


def _claims(db, current, prf_ids):
    """The caller's claims on these PRFs, with what the dashboard shows for each."""
    if not prf_ids:
        return []
    cadre = select(Cadre.name).join(WorkLog, WorkLog.cadre_id == Cadre.id).where(WorkLog.id == PaymentClaim.work_log_id).scalar_subquery()
    return (db.query(PaymentRequestFormClaim.prf_id, PaymentClaim, Staff, Region.id, Region.name, Facility.name, cadre)
            .join(PaymentClaim, PaymentClaim.id == PaymentRequestFormClaim.claim_id)
            .join(Staff, Staff.id == PaymentClaim.staff_id)
            .outerjoin(StaffAssignment, StaffAssignment.id == PaymentClaim.assignment_id)
            .outerjoin(Region, Region.id == StaffAssignment.region_id)
            .outerjoin(Facility, Facility.id == StaffAssignment.facility_id)
            .filter(PaymentRequestFormClaim.prf_id.in_(prf_ids), claim_visibility(current))
            .order_by(Staff.first_name, Staff.last_name, PaymentClaim.id).all())


def _proof(db, prf: PaymentRequestForm, claim_ids: list[int]) -> dict | None:
    """The proof uploaded for this PRF (one bank document for all its claims), newest first."""
    if not claim_ids:
        return None
    proofs = (db.query(PaymentProof).filter(PaymentProof.claim_id.in_(claim_ids))
              .order_by(PaymentProof.created_at.desc(), PaymentProof.id.desc()).all())
    chosen = next((p for p in proofs if (p.beneficiary_snapshot or {}).get("prf_number") == prf.prf_number), None) or (proofs[0] if proofs else None)
    if chosen is None:
        return None
    snapshot = chosen.beneficiary_snapshot or {}
    record = db.get(PaymentRecord, chosen.payment_record_id) if chosen.payment_record_id else None
    return {"proof_id": chosen.id, "claim_id": chosen.claim_id, "file_name": chosen.original_filename,
            "payment_reference": snapshot.get("payment_reference") or (record.payment_reference if record else None),
            "payment_date": snapshot.get("payment_date") or (str(record.payment_date) if record else None),
            "uploaded_by": (db.get(User, chosen.uploaded_by).full_name if chosen.uploaded_by else None),
            "uploaded_at": chosen.created_at}


def _status(claims: int, paid: int) -> str:
    return FULLY_PAID if claims and paid >= claims else PART_PAID if paid else AWAITING


def _add(totals: dict, currency: str, amount) -> None:
    totals[currency] = totals.get(currency, Decimal(0)) + Decimal(str(amount))


def _text(totals: dict) -> dict:
    return {currency: str(amount.quantize(Decimal("0.01"))) for currency, amount in sorted(totals.items())}


def overview(db, current, start: str, end: str, region_id: int | None = None, status: str | None = None) -> dict:
    months = _months(start, end)
    prfs = (db.query(PaymentRequestForm).filter(PaymentRequestForm.month.in_(months))
            .order_by(PaymentRequestForm.prf_date.desc(), PaymentRequestForm.id.desc()).all())
    by_prf = defaultdict(list)
    for prf_id, claim, name, rid, region, facility, cadre in _claims(db, current, [p.id for p in prfs]):
        by_prf[prf_id].append((claim, rid, region))
    regions, rows = {}, []
    for prf in prfs:
        claims = by_prf.get(prf.id)
        if not claims:
            continue  # nothing on this PRF is in the caller's scope
        for _, rid, region in claims:
            if rid:
                regions[rid] = region
        if region_id and not any(rid == region_id for _, rid, _ in claims):
            continue
        requested, paid_amount = {}, {}
        paid = 0
        for claim, _, _ in claims:
            _add(requested, claim.currency, claim.amount)
            _add(paid_amount, claim.currency, payments.paid_total(db, claim.id))
            paid += claim.payment_status in PAID
        proof = _proof(db, prf, [claim.id for claim, _, _ in claims])
        row_status = _status(len(claims), paid)
        days = None
        if row_status == FULLY_PAID and proof and proof["payment_date"]:
            from datetime import date
            days = (date.fromisoformat(str(proof["payment_date"])[:10]) - prf.prf_date).days
        rows.append({
            "id": prf.id, "prf_number": prf.prf_number, "prf_date": prf.prf_date, "month": prf.month,
            "regions": sorted({region for _, _, region in claims if region}),
            "claim_count": len(claims), "prf_claim_count": prf.claim_count, "paid_count": paid,
            "requested": _text(requested), "paid": _text(paid_amount), "status": row_status,
            "days_to_pay": days, "note": prf.note, "proof": proof,
            "recorded_by": db.get(User, prf.recorded_by).full_name, "recorded_at": prf.created_at,
        })
    all_rows = rows
    if status:
        rows = [row for row in rows if row["status"] == status]

    def sums(items, key):
        totals = {}
        for item in items:
            for currency, amount in item[key].items():
                _add(totals, currency, amount)
        return totals

    def outstanding(items):
        totals = sums(items, "requested")
        for currency, amount in sums(items, "paid").items():
            totals[currency] = totals.get(currency, Decimal(0)) - amount
        return {c: a for c, a in totals.items() if a > 0}

    open_rows = [row for row in all_rows if row["status"] != FULLY_PAID]
    days = [row["days_to_pay"] for row in all_rows if row["days_to_pay"] is not None]
    by_month = []
    for month in months:
        items = [row for row in all_rows if row["month"] == month]
        by_month.append({"month": month, "prfs": len(items), "requested": _text(sums(items, "requested")),
                         "paid": _text(sums(items, "paid"))})
    by_region = defaultdict(lambda: {"requested": {}, "paid": {}, "prfs": set()})
    for prf_id, claim, name, rid, region, facility, cadre in _claims(db, current, [row["id"] for row in all_rows]):
        entry = by_region[region or "—"]
        entry["prfs"].add(prf_id)
        _add(entry["requested"], claim.currency, claim.amount)
        _add(entry["paid"], claim.currency, payments.paid_total(db, claim.id))
    return {
        "start": start, "end": end, "region_id": region_id, "status": status,
        "regions": [{"id": rid, "name": name} for rid, name in sorted(regions.items(), key=lambda item: item[1])],
        "kpis": {
            "prfs": len(all_rows), "requested": _text(sums(all_rows, "requested")), "paid": _text(sums(all_rows, "paid")),
            "awaiting_proof": len(open_rows), "outstanding": _text(outstanding(open_rows)),
            "fully_paid": sum(1 for row in all_rows if row["status"] == FULLY_PAID),
            "average_days_to_pay": round(sum(days) / len(days), 1) if days else None,
        },
        "by_month": by_month,
        "by_region": [{"region": region, "prfs": len(entry["prfs"]), "requested": _text(entry["requested"]),
                       "paid": _text(entry["paid"])} for region, entry in sorted(by_region.items())],
        "prfs": rows,
    }


def visible_prf(db, current, prf_id: int) -> PaymentRequestForm:
    prf = db.get(PaymentRequestForm, prf_id)
    if prf is None or not _claims(db, current, [prf.id]):
        raise HTTPException(404, "PRF not found.")
    return prf


def beneficiaries(db, current, prf_id: int) -> dict:
    """Who is on the PRF (in the caller's scope), what each is owed and paid, and the proof for the PRF."""
    prf = visible_prf(db, current, prf_id)
    rows = []
    for _, claim, staff, rid, region, facility, cadre in _claims(db, current, [prf.id]):
        name = staff.legal_name
        record = (db.query(PaymentRecord).filter(PaymentRecord.claim_id == claim.id, PaymentRecord.status.in_(("PAID", "PARTIAL")))
                  .order_by(PaymentRecord.id.desc()).first())
        rows.append({"claim_id": claim.id, "provider_name": name, "cadre": cadre, "region": region, "facility": facility,
                     "amount": str(claim.amount), "paid": str(payments.paid_total(db, claim.id)), "currency": claim.currency,
                     "payment_status": claim.payment_status,
                     "payment_reference": record.payment_reference if record else None,
                     "payment_date": record.payment_date if record else None})
    return {"id": prf.id, "prf_number": prf.prf_number, "month": prf.month, "rows": rows,
            "proof": _proof(db, prf, [row["claim_id"] for row in rows])}


def proof_file(db, current, prf_id: int) -> PaymentProof:
    prf = visible_prf(db, current, prf_id)
    proof = _proof(db, prf, [claim.id for _, claim, *_ in _claims(db, current, [prf.id])])
    if proof is None:
        raise HTTPException(404, "No proof of payment has been uploaded for this PRF yet.")
    return db.get(PaymentProof, proof["proof_id"])


def list_form(db, current, prf_id: int) -> tuple[PaymentRequestForm, dict]:
    """The payment form for exactly the claims on the PRF: the list that was paid, to download again."""
    from . import payment_forms
    from .services_finance_exports import CLAIM_ID
    prf = visible_prf(db, current, prf_id)
    ids = {claim_id for (claim_id,) in db.query(PaymentRequestFormClaim.claim_id).filter_by(prf_id=prf.id)}
    form = payment_forms.services_form(db, current, prf.month, prf.region_id, include_prf=True)
    rows = [row for row in form["rows"] if row["claim_id"] in ids]
    if not rows:
        raise HTTPException(404, "None of this PRF's claims are in your finance scope.")
    form["rows"] = [{**row, "sn": index} for index, row in enumerate(rows, start=1)]
    form["report_rows"] = [row for row in form["report_rows"] if row[CLAIM_ID] in ids]
    form["totals"] = payment_forms._totals(rows, "total")
    form["activity"] = f"{form['activity']} - PRF {prf.prf_number}"
    form["prf_number"] = prf.prf_number
    return prf, form
