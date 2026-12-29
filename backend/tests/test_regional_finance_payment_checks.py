"""The CSO route for Payroll and CHW allowances: Regional Finance checks each provider's summary timesheet, bank account
and mobile number, approves the timesheets, signs the month, and the CSO receives the salary and allowance file."""
import pytest

from backend.models import AuditEvent, Staff, StaffAssignment
from .test_approval_finance_visibility import approve_to_regional_finance, prepare
from .test_ctc_facility_approval import no_provider_sms
from .test_finance_monthly_reports import all_cadres
from .test_finance_pack import month_of
from .test_salary_timesheets import staff_of
from .test_v22_finance import v22

pytestmark = pytest.mark.usefixtures("no_provider_sms")


def test_regional_finance_checks_payment_numbers_then_the_cso_receives_payroll_and_chw_allowance(api, db, period, v22):
    rf = v22["finance"]
    for user in (rf, "csofin1"):
        all_cadres(db, user)
    chw, hcp = staff_of(db, "chw1"), staff_of(db, "hcp1")
    saved = {s.id: (s.bank_name, s.bank_account_number, s.mobile_money_number) for s in (chw, hcp)}
    chw.bank_name, chw.bank_account_number, chw.mobile_money_number = "CRDB Bank", "0152278944001", "+255754000111"
    hcp.bank_name, hcp.bank_account_number, hcp.mobile_money_number = None, None, None
    db.commit()
    try:
        logs = [approve_to_regional_finance(api, prepare(api, db, period, v22, who, "PAYROLL"), rf) for who in ("chw1", "hcp1")]
        month, region = month_of(db, logs[0]["id"]), v22["region_id"]
        query = f"month={month}&region_id={region}&work_type=PAYROLL"

        # Before approving: each provider's summary timesheet, full bank account and mobile number, and who has no bank.
        checks = api.get(f"/finance/payment-checks?{query}", rf)
        rows = {row["staff_id"]: row for row in checks["providers"]}
        assert rows[chw.id]["bank_account_number"] == "0152278944001" and rows[chw.id]["bank_name"] == "CRDB Bank"
        assert rows[chw.id]["mobile_number"] == "+255754000111" and rows[chw.id]["mobile_is_wallet"]
        assert rows[chw.id]["attendance"] and rows[chw.id]["days"] >= 1 and not rows[chw.id]["bank_missing"]
        assert rows[hcp.id]["bank_missing"] and rows[hcp.id]["mobile_number"] == hcp.verified_phone
        # The CHW allowance goes to the mobile wallet; the HCP salary into the bank.
        assert rows[chw.id]["paid_by_mobile"] and not rows[hcp.id]["paid_by_mobile"]
        assert checks["bank_missing"] >= 1
        listing = api.get(f"/finance/bulk-review?work_type=PAYROLL&month={month}&region_id={region}", rf)
        assert {row["staff_id"] for row in listing["rows"]} >= {chw.id, hcp.id}
        viewed = db.query(AuditEvent).filter_by(entity_type="finance_payment_checks", action="view_payment_details",
                                                 entity_id=f"PAYROLL:{month}:{region}").count()
        assert viewed >= 1

        # Only Regional Finance, and only in its own regions, sees them.
        api.call("GET", f"/finance/payment-checks?{query}", "csofin1", expect=403)
        api.call("GET", f"/finance/payment-checks?{query}", "rpm1", expect=403)
        other = region + 100000
        api.call("GET", f"/finance/payment-checks?month={month}&region_id={other}&work_type=PAYROLL", rf, expect=403)

        # Approve each timesheet, sign the month, and it goes to the CSO.
        for log in logs:
            api.post(f"/worklogs/{log['id']}/actions/finance_timesheet_approve", rf, {"review_confirmed": True, "review_type": "PAYROLL"})
        report = api.get(f"/finance/monthly-report?{query}", rf)
        assert "bank_account_number" not in str(report["report"])  # the signed report never carries payment numbers
        signed = api.post("/finance/monthly-report/approve", rf, {
            "month": month, "region_id": region, "work_type": "PAYROLL", "review_confirmed": True, "expected_digest": report["digest"]})
        assert signed["state"] == "APPROVED"

        cso_id = db.query(StaffAssignment.organization_id).filter_by(staff_id=chw.id, end_date=None).scalar()
        received = api.get(f"/cso-finance/salary-timesheets?cso_id={cso_id}&month={month}", "csofin1")
        chw_row = next(p for p in received["providers"] if p["staff_id"] == chw.id)
        assert chw_row["monthly_salary"] == "150000.00" and chw_row["pay_components"]  # the CHW allowance package
        assert chw_row["payment_status"] != "PAID"
    finally:
        for staff_id, (bank, account, mobile) in saved.items():
            person = db.get(Staff, staff_id)
            person.bank_name, person.bank_account_number, person.mobile_money_number = bank, account, mobile
        db.commit()
