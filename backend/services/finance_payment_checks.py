"""What Regional Finance checks for each provider before approving and sending a region's month.

For every provider with RM-authorized work in the month: the summary timesheet (each day worked or on leave, its hours
and times, days signed) and where they will be paid: the bank account the CSO pays HCP and Data Clerk salaries into,
the mobile wallet the CSO pays CHW allowances to, and the mobile number FHI360 pays Services to. The numbers are shown in full so they can be checked, so every view is
audited. The month's report and its sign-off are not changed by this: they never carry payment details.
"""
from fastapi import HTTPException

from ..core import audit
from ..models import Staff
from .finance_reports import monthly_summary
from .provider_payment_details import details
from .v22_scope import regions_for


def payment_checks(db, current, month, region_id, work_type):
    if not current.unrestricted and region_id not in regions_for(current):
        raise HTTPException(403, "This region is outside your Regional Finance scope.")
    report = monthly_summary(db, current, month, region_id, work_type, daily=True)
    ids = {p["staff_id"] for p in report["providers"]}
    people = {s.id: s for s in db.query(Staff).filter(Staff.id.in_(ids or {-1}))}
    rows = []
    for provider in report["providers"]:
        staff = people[provider["staff_id"]]
        pay = details(staff)
        # Government facility staff are paid for Services only, so they have no bank account to check.
        services_only = staff.facility_staff_type == "GOVERNMENT"
        # CHWs are paid their allowance to the mobile wallet, so they need no bank account either.
        chw = provider["cadre_code"] == "CHW"
        rows.append({
            "staff_id": staff.id, "provider_name": provider["provider_name"], "cadre_code": provider["cadre_code"],
            "cadre_name": provider["cadre_name"], "facility_name": provider["facility_name"],
            "community_area_name": provider.get("community_area_name"),
            "days": provider["days"], "hours": provider["hours"], "days_signed": provider.get("days_signed", 0),
            "leave_days": provider.get("leave_days", {}), "salary_scale": provider.get("salary_scale"),
            "attendance": provider.get("attendance", []),
            "bank_name": pay["bank_name"], "bank_account_number": pay["bank_account_number"], "bank_branch": pay["bank_branch"],
            # FHI360 pays Services to the wallet number when one is saved, otherwise to the registered phone.
            "mobile_number": pay["mobile_money_number"] or staff.verified_phone,
            "mobile_is_wallet": bool(pay["mobile_money_number"]),
            "paid_by_mobile": chw,
            "bank_missing": not services_only and not chw and not (pay["bank_name"] and pay["bank_account_number"]),
        })
    audit.record(db, current, "finance_payment_checks", f"{work_type}:{month}:{region_id}", "view_payment_details",
                 after={"month": month, "region_id": region_id, "work_type": work_type, "providers": len(rows)})
    db.commit()
    return {"month": month, "region_id": region_id, "work_type": work_type, "providers": rows,
            "bank_missing": sum(row["bank_missing"] for row in rows)}
