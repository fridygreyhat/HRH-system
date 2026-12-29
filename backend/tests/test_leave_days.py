"""Sick and maternity leave on the Payroll timesheet, and the payment form split between CHWs and other cadres."""
import io
from datetime import date, timedelta

import pytest
from openpyxl import load_workbook

from backend.models import Staff, StaffAssignment, User, WorkLog, WorkLogEntry, utcnow
from backend.services import payment_forms, public_holidays
from backend.services import worklog_workflow as wf
from backend.services.forms import review_summary
from .conftest import make_period
from .test_payment_forms import readable_pdf  # noqa: F401


@pytest.fixture
def draft(api, db):
    """An empty Payroll draft of clerk1's in a test month of its own, removed afterwards."""
    period = make_period(api, db)
    staff = db.query(Staff).join(User, User.id == Staff.user_id).filter(User.username == "clerk1").one()
    placement = db.query(StaffAssignment).filter_by(staff_id=staff.id).first()
    log = WorkLog(staff_id=staff.id, assignment_id=placement.id, cadre_id=staff.cadre_id, period_id=period["id"],
                  workflow_version=2, work_type="PAYROLL", status="DRAFT")
    db.add(log)
    db.commit()
    yield {"id": log.id, "start": date.fromisoformat(period["start_date"]), "end": date.fromisoformat(period["end_date"])}
    db.rollback()
    db.get(WorkLog, log.id).status = "CANCELLED"  # its audit trail keeps it; cancelled work is counted nowhere
    db.commit()


def working_days(db, start, end):
    holidays = {row["date"] for row in public_holidays.between(db, start, end)}
    return [start + timedelta(days=n) for n in range((end - start).days + 1)
            if (start + timedelta(days=n)).weekday() != 6 and (start + timedelta(days=n)).isoformat() not in holidays]


def test_leave_from_one_day_to_another_marks_each_working_day_and_is_not_counted_as_work(api, db, draft):
    start = draft["start"]  # a Monday
    end = start + timedelta(days=7)  # to the next Monday: the Sunday between is not a leave day
    log = api.post(f"/worklogs/{draft['id']}/leave", "clerk1",
                   {"leave_type": "SICK", "start_date": str(start), "end_date": str(end), "note": "Admitted to hospital"})
    expected = working_days(db, start, end)
    leave = [e for e in log["entries"] if e["leave_type"] == "SICK"]
    assert [e["entry_date"] for e in leave] == [str(day) for day in expected]
    assert all(float(e["hours_worked"]) == 0 and e["evidence_text"] == "Admitted to hospital" for e in leave)
    assert log["totals"]["days"] == 0 and float(log["totals"]["hours"]) == 0
    assert log["totals"]["leave_days"] == {"SICK": len(expected), "MATERNITY": 0, "PATERNITY": 0}

    # A Saturday leave day is not a short Saturday clinic, and a leave-only timesheet can be submitted.
    row = db.get(WorkLog, draft["id"])
    assert not [a for a in review_summary(db, row)["anomalies"] if a["code"] in {"SATURDAY_HOURS", "DAILY_HOURS"}]
    row.attested_at = utcnow()
    wf._validate_submission(db, row)
    db.rollback()

    # Changing the type of days already on leave is allowed; work is never written over a leave day.
    log = api.post(f"/worklogs/{draft['id']}/leave", "clerk1",
                   {"leave_type": "MATERNITY", "start_date": str(start), "end_date": str(start)})
    assert log["totals"]["leave_days"] == {"SICK": len(expected) - 1, "MATERNITY": 1, "PATERNITY": 0}
    # Paternity leave is recorded the same way, as its own type of leave day.
    log = api.post(f"/worklogs/{draft['id']}/leave", "clerk1",
                   {"leave_type": "PATERNITY", "start_date": str(expected[1]), "end_date": str(expected[1])})
    assert log["totals"]["leave_days"] == {"SICK": len(expected) - 2, "MATERNITY": 1, "PATERNITY": 1}
    api.post(f"/worklogs/{draft['id']}/leave", "clerk1",
             {"leave_type": "ANNUAL", "start_date": str(start), "end_date": str(start)}, expect=422)
    api.put(f"/worklogs/{draft['id']}/entries/{start}", "clerk1", {"activity_key": "daily_attendance", "hours_worked": 8}, expect=409)

    # Removing a leave day lets work be recorded on it, and then leave cannot be recorded over that work.
    api.call("DELETE", f"/worklogs/{draft['id']}/entries/{start}", "clerk1")
    assert db.query(WorkLogEntry).filter_by(work_log_id=draft["id"], entry_date=start).count() == 0
    entry = WorkLogEntry(work_log_id=draft["id"], entry_date=start, hours_worked=8, evidence_text="")
    db.add(entry)
    db.commit()
    refused = api.post(f"/worklogs/{draft['id']}/leave", "clerk1",
                       {"leave_type": "SICK", "start_date": str(start), "end_date": str(end)}, expect=409)
    assert "Work is already recorded" in refused["detail"]


def test_leave_is_refused_outside_the_month_in_the_future_on_services_or_for_someone_else(api, db, draft):
    start = draft["start"]
    body = {"leave_type": "SICK", "start_date": str(start - timedelta(days=3)), "end_date": str(start)}
    assert "must be between" in api.post(f"/worklogs/{draft['id']}/leave", "clerk1", body, expect=422)["detail"]
    sunday = start + timedelta(days=6)
    only_sunday = {"leave_type": "SICK", "start_date": str(sunday), "end_date": str(sunday)}
    assert "no working day" in api.post(f"/worklogs/{draft['id']}/leave", "clerk1", only_sunday, expect=422)["detail"]
    unknown = {"leave_type": "ANNUAL", "start_date": str(start), "end_date": str(start)}
    assert "leave type" in api.post(f"/worklogs/{draft['id']}/leave", "clerk1", unknown, expect=422)["detail"]
    api.post(f"/worklogs/{draft['id']}/leave", "chw1", {"leave_type": "SICK", "start_date": str(start), "end_date": str(start)}, expect=404)  # not theirs to see
    row = db.get(WorkLog, draft["id"])
    row.work_type = "SERVICES"
    db.commit()
    try:
        ok = {"leave_type": "SICK", "start_date": str(start), "end_date": str(start)}
        assert "Payroll" in api.post(f"/worklogs/{draft['id']}/leave", "clerk1", ok, expect=422)["detail"]
    finally:
        row.work_type = "PAYROLL"
        db.commit()


def _payroll_form():
    def person(sn, name, code, cadre, salary):
        return {"sn": sn, "name": name, "cadre": cadre, "cadre_code": code, "region": "Lindi", "facility": "Police Dispensary",
                "salary": salary, "days": 20, "subtotal": salary, "total": salary, "currency": "TZS", "bank_name": "NMB",
                "bank_account_number": "0123", "bank_branch": "Lindi", "checks": []}
    rows = [person(1, "Amina CHW", "CHW", "Community Health Worker", "150000"),
            person(2, "Juma HCP", "HCP", "Health Care Provider", "1200000"),
            person(3, "Neema Clerk", "DATA_CLERK", "Data Clerk", "800000"),
            person(4, "Saidi CHW", "CHW", "Community Health Worker", "150000")]
    return {"kind": "PAYROLL", "month": "2026-11", "organization_name": "Shdepha", "activity": "Monthly salary payments",
            "venue": "Lindi", "columns": payment_forms.PAYROLL_COLUMNS, "rows": rows, "totals": {"TZS": "2300000"}}


def test_the_payment_form_lists_chws_apart_and_hcps_with_data_clerks_together(readable_pdf):
    chw, others = payment_forms.parts(_payroll_form())
    assert [r["name"] for r in chw["rows"]] == ["Amina CHW", "Saidi CHW"] and [r["sn"] for r in chw["rows"]] == [1, 2]
    assert chw["totals"] == {"TZS": "300000"} and chw["activity"].startswith("CHW monthly allowance payments - Shdepha")
    assert [r["name"] for r in others["rows"]] == ["Juma HCP", "Neema Clerk"] and others["totals"] == {"TZS": "2000000"}
    assert "Monthly salary payments" in others["activity"]

    book = load_workbook(io.BytesIO(payment_forms.xlsx_file(_payroll_form())))
    assert book.sheetnames == ["CHW allowance", "HCP and Data Clerk"]
    assert [book["CHW allowance"].cell(row, 2).value for row in (8, 9)] == ["Amina CHW", "Saidi CHW"]
    assert [book["HCP and Data Clerk"].cell(row, 2).value for row in (8, 9)] == ["Juma HCP", "Neema Clerk"]
    # CHWs are paid an allowance: their sheet says so; HCPs and Data Clerks keep "Monthly salary".
    assert book["CHW allowance"].cell(7, 6).value == "Monthly allowance"
    assert book["HCP and Data Clerk"].cell(7, 6).value == "Monthly salary"

    pdf = payment_forms.pdf_file(_payroll_form())
    assert pdf.index(b"CHW monthly allowance payments") < pdf.index(b"Juma HCP")
    assert b"TOTAL \\(2 people\\)" in pdf and b"300,000" in pdf and b"2,000,000" in pdf
    assert b"Total amount is the monthly allowance." in pdf and b"Total amount is the monthly salary." in pdf


def test_a_form_with_one_kind_of_cadre_is_not_split():
    form = _payroll_form()
    form["rows"] = [r for r in form["rows"] if r["cadre_code"] != "CHW"]
    assert payment_forms.parts(form) == [form]
    assert load_workbook(io.BytesIO(payment_forms.xlsx_file(form))).sheetnames == ["Payment form"]
