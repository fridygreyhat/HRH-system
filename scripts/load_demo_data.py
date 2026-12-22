#!/usr/bin/env python
"""Add demo accounts and work to a local database so the whole flow can be tried with real logins.

Run by hand only, never at startup or from a build:  .venv/bin/python scripts/load_demo_data.py --yes
Work goes through the real API, so nothing here can bypass an approval rule. Every name starts with DEMO and
every account uses one generated password, printed once and saved to .data/demo-logins.txt (git-ignored).
Audit tables are append-only, so take a database backup first if you may want to go back.
"""
import argparse
import os
import secrets
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from backend.core.period_dates import pay_month_of, pay_month_range  # noqa: E402
from backend.core.roles import (  # noqa: E402
    CENTRAL_ADMIN, CSO_FINANCE, CSO_TECHNICAL, FACILITY_IN_CHARGE, FHI360_FINANCE, PROVIDER, REGIONAL_FINANCE, RPM, SUPERVISOR, TECHNICAL_OFFICER,
)
from backend.core.security import create_access_token, hash_password  # noqa: E402
from backend.core.timeutil import local_today  # noqa: E402
from backend.db.session import SessionLocal  # noqa: E402
from backend.main import app  # noqa: E402
from backend.models import (  # noqa: E402
    Cadre, CommunityArea, CSORegionAssignment, District, Facility, FundingSource, MonthlyServiceBudget, Organization, PayPeriod,
    Region, Role, Staff, StaffAssignment, User, UserReviewCadre, UserRole, UserScope, Ward,
)
from backend.services import public_holidays  # noqa: E402

GPS = {"gps_lat": -7.77, "gps_lon": 35.69, "gps_accuracy_m": 10}
SCALES = {"CHW": ("TGHS A", "650000.00"), "DATA_CLERK": ("TGS C", "800000.00"), "HCP": ("TGHS B", "1200000.00")}
CHECKED = {"review_confirmed": True}


def previous_month(month):
    return pay_month_of(pay_month_range(month)[0] - timedelta(days=30))


def month_name(month):
    return pay_month_range(month)[1].strftime("%B %Y")


class Demo:
    def __init__(self, db, password):
        self.db, self.password, self.client, self.logins = db, password, TestClient(app), []
        self.cadres = {c.code: c for c in db.query(Cadre)}
        self.phone = 255700000100

    def user(self, username, full_name, roles, scopes=(), cadres=()):
        self.phone += 1
        user = User(username=username, full_name=full_name, phone=f"+{self.phone}", hashed_password=hash_password(self.password),
                    must_change_password=False)
        self.db.add(user)
        self.db.flush()
        for role in self.db.query(Role).filter(Role.name.in_(roles)):
            self.db.add(UserRole(user_id=user.id, role_id=role.id))
        self.db.add_all(UserScope(user_id=user.id, **scope) for scope in scopes)
        self.db.add_all(UserReviewCadre(user_id=user.id, cadre_id=self.cadres[code].id) for code in cadres)
        self.logins.append((username, full_name))
        return user

    def provider(self, username, first, last, cadre, placement, start):
        user = self.user(username, f"DEMO {first} {last}", [PROVIDER])
        scale = SCALES[cadre][0]
        staff = Staff(user_id=user.id, cadre_id=self.cadres[cadre].id, first_name="DEMO " + first, last_name=last, verified_phone=user.phone,
                      salary_scale=scale, employment_start_date=start, enrollment_source="MANUAL", payment_method="BANK",
                      payment_provider="DEMO Bank", payment_account=f"DEMO-{user.id:06d}", bank_name="DEMO Bank",
                      bank_account_number=f"0015{user.id:08d}", bank_branch="DEMO Branch", mobile_money_number=user.phone)
        self.db.add(staff)
        self.db.flush()
        self.db.add(StaffAssignment(staff_id=staff.id, start_date=start, **placement))
        return username

    def call(self, method, path, username, **options):
        user = self.db.query(User).filter_by(username=username).one()
        response = self.client.request(method, path, headers={"Authorization": f"Bearer {create_access_token(user)}"}, **options)
        if response.status_code >= 300:
            raise SystemExit(f"{method} {path} as {username}: {response.status_code} {response.text[:400]}")
        return response.json()

    def timesheet(self, provider, period, kind, days, activity_key=None):
        """Record real entries through the API, as the provider would."""
        log = self.call("POST", "/worklogs", provider, json={"period_id": period.id, "work_type": kind})
        detail = self.call("GET", f"/worklogs/{log['id']}", provider)
        cadre = detail["cadre"]
        # Payroll timesheets record daily attendance only; Services use the first service activity.
        activity = next((a for a in cadre["activities"] if a["key"] == activity_key), None) or \
            next((a for a in cadre["activities"] if a.get("item_type") == kind and a["key"] != "daily_attendance"), None) or \
            next(a for a in cadre["activities"] if a["key"] == "daily_attendance")
        self.record(provider, log["id"], cadre, activity, days, kind)
        return log["id"], kind

    def record(self, provider, log_id, cadre, activity, days, kind="PAYROLL"):
        kinds = {field["key"]: field["field_type"] for field in cadre["fields"]}
        measures = {key: True if kinds.get(key) == "BOOLEAN" else 3 for key in activity["fields"]}
        for day in days:
            body = {"activity_key": activity["key"], "evidence_text": "DEMO aggregate counts only", "measures": measures, **GPS}
            # Some days take the hours worked, others a start and end time; the server reads the one it needs.
            # Services days are short (at most 4 hours on a weekday) and come after the Payroll hours.
            body.update({"hours_worked": 8, "start_time": "08:00", "end_time": "16:00"} if kind == "PAYROLL" else
                        {"hours_worked": 3, "start_time": "16:00", "end_time": "19:00"})
            self.call("PUT", f"/worklogs/{log_id}/entries/{day}", provider, json=body)

    def submit(self, provider, log):
        self.call("POST", f"/worklogs/{log[0]}/actions/submit", provider, json={"attest": True})

    def act(self, log, action, username, **extra):
        return self.call("POST", f"/worklogs/{log[0]}/actions/{action}", username, json={**CHECKED, "review_type": log[1], **extra})


def services_in_progress(demo, db, provider, tech_user, region, month):
    """A Services timesheet part way through the month, so the provider's progress card has something to show."""
    today = local_today()
    first = pay_month_range(month)[0]
    demo.call("GET", "/admin/pay-periods", provider)  # opens the month, as any provider's visit does
    period = db.query(PayPeriod).filter_by(start_date=first, region_id=None).one()
    cadre_id = db.query(Staff.cadre_id).join(User, User.id == Staff.user_id).filter(User.username == provider).scalar()
    log = demo.call("POST", "/worklogs", provider, json={"period_id": period.id, "work_type": "SERVICES"})
    days = [day for day in workdays(month, public_holidays.between(db, *pay_month_range(month))) if day < today.isoformat()]
    plan = (("Index testing", "Upimaji wa Index", 10, "index_testing", days[:6]), ("SNS testing", "Upimaji wa SNS", 5, "sns_rnr_testing", days[6:8]),
            ("Mobile clinic", "Kliniki tembezi", 10, None, days[8:10]))
    for label_en, label_sw, minimum, template, chosen in plan:
        demo.call("POST", "/rates", tech_user, json={
            "label_en": label_en, "label_sw": label_sw, "cadre_id": cadre_id, "region_id": region.id, "item_type": "SERVICES", "form_mode": "SINGLE",
            **({"template_key": template} if template else {}), "unit_type": "PER_DAY", "rate_value": 20000, "currency": "TZS",
            "effective_start_date": first.isoformat(), "min_days_per_month": minimum})
        detail = demo.call("GET", f"/worklogs/{log['id']}", provider)
        activity = next(item for item in detail["cadre"]["activities"] if item["label_en"] == label_en)
        demo.record(provider, log["id"], detail["cadre"], activity, chosen, "SERVICES")


def workdays(month, holidays, limit=None):
    start, end = pay_month_range(month)
    days = [start + timedelta(days=offset) for offset in range((end - start).days + 1)]
    skipped = {row["date"] for row in holidays}
    chosen = [day.isoformat() for day in days if day.weekday() < 5 and day.isoformat() not in skipped]
    return chosen[:limit] if limit else chosen


def load(password):
    with SessionLocal() as db:
        if db.query(User).filter(User.username.like("demo_%")).first():
            raise SystemExit("Demo data is already loaded.")
        demo = Demo(db, password)
        today = local_today()
        current = pay_month_of(today)
        october = previous_month(current)
        september = previous_month(october)
        august = previous_month(september)
        start = pay_month_range(september)[0] - timedelta(days=60)

        fhi360 = db.query(Organization).filter_by(type="FHI360").one()
        cso = Organization(name="DEMO CSO", code="DEMO-CSO", type="CSO")
        db.add(cso)
        iringa, njombe = (db.query(Region).filter_by(name=name).one() for name in ("Iringa", "Njombe"))
        db.flush()
        db.add_all(CSORegionAssignment(organization_id=cso.id, region_id=region.id) for region in (iringa, njombe))
        places = {}
        for region in (iringa, njombe):
            district = db.query(District).filter_by(region_id=region.id).order_by(District.name).first()
            ward = db.query(Ward).filter_by(district_id=district.id).order_by(Ward.name).first()
            facility = Facility(ward_id=ward.id, name=f"DEMO {region.name} Dispensary", facility_type="PUBLIC")
            area = CommunityArea(district_id=district.id, ward_id=ward.id, name=f"DEMO {region.name} Village")
            db.add_all([facility, area])
            db.flush()
            places[region.name] = {"region_id": region.id, "district_id": district.id, "ward_id": ward.id, "organization_id": cso.id,
                                   "facility": facility, "area": area}

        def at_facility(name):
            place = {k: v for k, v in places[name].items() if k not in ("facility", "area")}
            return {**place, "facility_id": places[name]["facility"].id}

        def in_community(name):
            place = {k: v for k, v in places[name].items() if k not in ("facility", "area")}
            return {**place, "community_area_id": places[name]["area"].id}

        both = [{"region_id": iringa.id}, {"region_id": njombe.id}]
        everyone = ("CHW", "HCP", "DATA_CLERK")
        demo.user("demo_admin", "DEMO Second Admin", [CENTRAL_ADMIN])
        demo.user("demo_ctc", "DEMO CTC In-Charge Iringa", [SUPERVISOR], [{"facility_id": places["Iringa"]["facility"].id}])
        demo.user("demo_ctc_njombe", "DEMO CTC In-Charge Njombe", [SUPERVISOR], [{"facility_id": places["Njombe"]["facility"].id}])
        demo.user("demo_cso_tech", "DEMO CSO Technical Officer", [CSO_TECHNICAL], [{"organization_id": cso.id}, *both], everyone)
        demo.user("demo_facility_ic", "DEMO Facility In-Charge", [FACILITY_IN_CHARGE], [{"facility_id": places["Iringa"]["facility"].id}])
        for code in everyone:
            demo.user(f"demo_tech_{code.lower()}", f"DEMO Technical Officer {code}", [TECHNICAL_OFFICER], both, [code])
        demo.user("demo_rm", "DEMO RM (two regions)", [RPM], both)
        demo.user("demo_regional_finance", "DEMO Regional Finance", [REGIONAL_FINANCE], both, everyone)
        demo.user("demo_central_finance", "DEMO Central Finance", [FHI360_FINANCE], [{"organization_id": fhi360.id}, *both], everyone)
        demo.user("demo_cso", "DEMO CSO Finance", [CSO_FINANCE], [{"organization_id": cso.id}, *both], everyone)
        chw = demo.provider("demo_chw", "Asha", "Facility", "CHW", at_facility("Iringa"), start)
        community = demo.provider("demo_chw_community", "Neema", "Community", "CHW", in_community("Iringa"), start)
        hcp = demo.provider("demo_hcp", "Rehema", "Nurse", "HCP", at_facility("Iringa"), start)
        clerk = demo.provider("demo_clerk", "Baraka", "Clerk", "DATA_CLERK", at_facility("Iringa"), start)
        njombe_hcp = demo.provider("demo_hcp_njombe", "Daudi", "Njombe", "HCP", at_facility("Njombe"), start)
        periods = {}
        for month in (august, september, october):
            first, last = pay_month_range(month)
            existing = db.query(PayPeriod).filter_by(start_date=first, end_date=last, region_id=None).first()
            periods[month] = existing or PayPeriod(start_date=first, end_date=last, period_label=month_name(month), status="OPEN")
            db.add(periods[month])
        db.commit()

        for code, (scale, amount) in SCALES.items():
            demo.call("PUT", "/salary-amounts", "demo_central_finance", json={"scale": scale, "start_month": september, "monthly_amount": amount})
        ctc = {chw: "demo_ctc", community: "demo_cso_tech", hcp: "demo_ctc", clerk: "demo_ctc", njombe_hcp: "demo_ctc_njombe"}
        tech = {chw: "demo_tech_chw", community: "demo_tech_chw", hcp: "demo_tech_hcp", clerk: "demo_tech_data_clerk", njombe_hcp: "demo_tech_hcp"}

        def until(provider, log, stage):
            demo.submit(provider, log)
            if stage == "ctc":
                return
            demo.act(log, "verify", ctc[provider])
            if stage == "technical":
                return
            endorsed = demo.act(log, "endorse", tech[provider])
            # With RM approval switched off (the default), the technical review already approved it.
            if stage == "rm" or endorsed["status"] != "PENDING_RPM_AUTHORIZATION":
                return
            demo.act(log, "authorize", "demo_rm")

        # September: finished and signed, so CSO Finance has a salary file to open straight away.
        holidays = public_holidays.between(db, *pay_month_range(september))
        days = workdays(september, holidays)
        for provider in (chw, community, hcp, clerk, njombe_hcp):
            log = demo.timesheet(provider, periods[september], "PAYROLL", days)
            until(provider, log, "approved")
            # Regional Finance approves each timesheet before signing the month for the CSO.
            demo.act(log, "finance_timesheet_approve", "demo_regional_finance")
        for region in (iringa, njombe):
            path = f"/finance/monthly-report?month={september}&region_id={region.id}&work_type=PAYROLL"
            report = demo.call("GET", path, "demo_regional_finance")
            demo.call("POST", "/finance/monthly-report/approve", "demo_regional_finance", json={
                "month": september, "region_id": region.id, "work_type": "PAYROLL", "review_confirmed": True, "expected_digest": report["digest"]})

        # October: one timesheet waiting at each desk, so every login has something to review.
        holidays = public_holidays.between(db, *pay_month_range(october))
        days = workdays(october, holidays)
        until(chw, demo.timesheet(chw, periods[october], "PAYROLL", days), "ctc")
        until(community, demo.timesheet(community, periods[october], "PAYROLL", days), "technical")
        until(hcp, demo.timesheet(hcp, periods[october], "PAYROLL", days), "rm")
        until(njombe_hcp, demo.timesheet(njombe_hcp, periods[october], "PAYROLL", days), "rm")
        until(clerk, demo.timesheet(clerk, periods[october], "PAYROLL", days), "technical")

        # August: the other two cadres at the same facility, so the CTC In-Charge has all three to verify.
        days = workdays(august, public_holidays.between(db, *pay_month_range(august)))
        until(hcp, demo.timesheet(hcp, periods[august], "PAYROLL", days), "ctc")
        until(clerk, demo.timesheet(clerk, periods[august], "PAYROLL", days), "ctc")
        until(community, demo.timesheet(community, periods[august], "PAYROLL", days), "ctc")
        days = workdays(october, holidays)

        # Services: one at Technical, one at Regional Finance, one with Central Finance.
        first = pay_month_range(october)[0].isoformat()

        def service(provider, tech_user, region):
            cadre_id = db.query(Staff.cadre_id).join(User, User.id == Staff.user_id).filter(User.username == provider).scalar()
            rate = demo.call("POST", "/rates", tech_user, json={
                "label_en": "DEMO outreach service", "label_sw": "DEMO huduma", "cadre_id": cadre_id,
                "region_id": region.id, "item_type": "SERVICES", "form_mode": "SINGLE", "unit_type": "PER_DAY", "rate_value": 20000,
                "currency": "TZS", "effective_start_date": first, "min_days_per_month": 0})
            return demo.timesheet(provider, periods[october], "SERVICES", days[:5], rate["key"])

        until(njombe_hcp, service(njombe_hcp, "demo_tech_hcp", njombe), "technical")
        waiting = service(hcp, "demo_tech_hcp", iringa)
        until(hcp, waiting, "approved")
        central = service(community, "demo_tech_chw", iringa)
        until(community, central, "approved")
        finance = db.query(User).filter_by(username="demo_regional_finance").one()
        db.add(MonthlyServiceBudget(region_id=iringa.id, month=october, currency="TZS", allocated_amount=5000000, deducted_amount=0,
                                    document_name="demo-budget.csv", document_type="text/csv", document_data=b"DEMO budget\n5000000\n",
                                    uploaded_by=finance.id))
        db.commit()
        source = db.query(FundingSource).filter_by(name="PnP").one()
        demo.act(central, "finance_timesheet_approve", "demo_regional_finance")
        reviewed = demo.act(central, "finance_review", "demo_regional_finance", funding_source_id=source.id)
        reviewer = db.query(User).filter_by(username="demo_central_finance").one()
        demo.call("POST", "/finance/channel", "demo_regional_finance", json={
            "work_log_id": central[0], "target_payor_id": reviewed["finance_snapshot"]["payor_org_id"], "review_confirmed": True,
            "review_type": "SERVICES", "expected_version": reviewed["version"],
            "expected_review_token": reviewed["finance_snapshot"]["review_token"], "central_reviewer_id": reviewer.id})
        services_in_progress(demo, db, hcp, "demo_tech_hcp", iringa, current)
        return demo.logins, month_name(september), month_name(october), month_name(current)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yes", action="store_true", help="add demo data to the database in DATABASE_URL")
    if not parser.parse_args().yes:
        parser.error("this writes to the database; pass --yes to continue")
    # Demo accounts share one password and cover every role: never in a live system.
    if os.getenv("APP_ENV", "").strip().lower() == "production" or os.getenv("HRH_ALLOW_DEMO") != "1":
        parser.error("demo data is for test systems only; set HRH_ALLOW_DEMO=1 (and not APP_ENV=production) to continue")
    password = "Demo-" + secrets.token_urlsafe(9)
    logins, september, october, current = load(password)
    lines = [f"Password for every account below: {password}", *[f"{username}  ({name})" for username, name in logins]]
    target = Path(__file__).resolve().parent.parent / ".data" / "demo-logins.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("\n".join(lines) + "\n")
    target.chmod(0o600)
    print("\n".join(lines))
    print(f"\nSigned and ready for the CSO: {september}. Waiting at each desk: {october}. Open for new entries: {current}.")


if __name__ == "__main__":
    main()
