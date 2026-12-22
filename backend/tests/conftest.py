"""Acceptance harness using a throwaway PostgreSQL database.

Set HRH_TEST_DATABASE to an unused test-only name before running. Never target
production: the selected test database is dropped and recreated.
"""
import contextlib
import functools
import calendar
import itertools
import os
from datetime import date, timedelta
from functools import partial
from unittest.mock import patch

import psycopg2
import pytest

BASE_URL = os.environ.get("DATABASE_URL", "postgresql+psycopg2://hrh_user:hrh_password@db:5432/hrh_db")
TEST_DB = os.environ.get("HRH_TEST_DATABASE", "hrh_test")
os.environ["DATABASE_URL"] = BASE_URL.rsplit("/", 1)[0] + "/" + TEST_DB
# Tests read SMS codes from API responses (mock gateway only); sample data comes from tests/demo_data.py.
os.environ.update({"SMS_GATEWAY_TYPE": "mock", "EXPOSE_DEV_OTP": "true", "UPLOAD_DIR": "/tmp/hrh-test-uploads", "ENABLE_API_DOCS": "true"})
os.environ.setdefault("SECRET_KEY", "test-only-signing-key-never-used-outside-the-test-suite")

PASSWORD = "Demo@12345"
ADMIN_PASSWORD = "Admin-test-12345"


def _admin_dsn() -> str:
    return BASE_URL.replace("postgresql+psycopg2://", "postgresql://").rsplit("/", 1)[0] + "/postgres"


@pytest.fixture(scope="session")
def client():
    conn = psycopg2.connect(_admin_dsn())
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {TEST_DB}")
    conn.close()

    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head")
    from backend.seed import main as seed_main

    from backend.core import config as app_config

    with patch.object(app_config, "ADMIN_PASSWORD", ADMIN_PASSWORD):
        seed_main()
    from backend.db.session import SessionLocal
    from backend.tests.demo_data import seed_test_data

    with SessionLocal() as session:
        seed_test_data(session)
        # Tests act as the bootstrap administrator directly, so skip its first-sign-in password change.
        from backend.models import SystemSetting, User

        session.query(User).filter(User.username == "admin").update({User.must_change_password: False})
        # The acceptance suite uses archived periods; keep that separate from
        # the standard 72-hour grace policy.
        session.merge(SystemSetting(key="backdate_grace_hours", value=1000000))
        # Legacy OTP-specific regression cases opt in; the app default is now off.
        session.merge(SystemSetting(key="provider_otp_required", value=True))
        # Likewise the RM step: the app default is off; tests of the RM step keep it, test_no_rm_approval switches it off.
        session.merge(SystemSetting(key="rm_approval_required", value=True))
        # And Payroll's daily forms: the app records time only; test_payroll_time_only switches that on.
        session.merge(SystemSetting(key="payroll_time_only", value=False))
        # Most tests record full-day Services entries; the four-hour Services day has its own test.
        session.merge(SystemSetting(key="services_max_daily_hours", value=9.0))
        session.commit()
    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db(client):
    from backend.db.session import SessionLocal

    session = SessionLocal()
    yield session
    session.close()


def pytest_configure(config):
    config.addinivalue_line("markers", "real_payment_code: run the real SMS-code check on payment details")


_tins = itertools.count(900_000_001)
_national_ids = itertools.count(1)


def national_id() -> dict:
    """A National ID (NIDA) no other test staff record has: 20 digits, written 19900101-00000-00000-01."""
    digits = f"19900101{next(_national_ids):012d}"
    return {"id_type": "NIDA", "id_number": f"{digits[:8]}-{digits[8:13]}-{digits[13:18]}-{digits[18:]}"}


@functools.lru_cache(maxsize=1)
def _hcp_cadre_id() -> int | None:
    from backend.db.session import SessionLocal
    from backend.models import Cadre
    with SessionLocal() as session:
        return session.query(Cadre.id).filter(Cadre.code == "HCP").scalar()


def provider_pay(staff: dict) -> dict:
    """Fill in a unique TIN, bank details, National ID and (for an HCP) the facility staff type where a test leaves them out."""
    if "facility_staff_type" not in staff and staff.get("cadre_id") == _hcp_cadre_id():
        staff = {**staff, "facility_staff_type": "GOVERNMENT"}
    if "id_number" not in staff:  # required at registration; only test_staff_national_id.py is about that rule
        staff = {**national_id(), **staff}
    if "tin_number" in staff and "bank_account_number" in staff:
        return staff
    tin = str(next(_tins))
    return {"tin_number": tin, "bank_name": "NMB", "bank_account_number": f"40{tin}", **staff}


class Api:
    def __init__(self, client):
        self.client = client
        self.tokens: dict[str, str] = {}

    def token(self, user: str) -> str:
        if user not in self.tokens:
            password = ADMIN_PASSWORD if user == "admin" else PASSWORD
            r = self.client.post("/auth/login", data={"username": user, "password": password})
            assert r.status_code == 200, r.text
            self.tokens[user] = r.json()["access_token"]
        return self.tokens[user]

    def call(self, method: str, path: str, user: str, json=None, expect: int | None = None, capture_location=True, **kwargs):
        # Normal flows include a successful browser location capture.
        # Location validation tests explicitly opt out to test missing data.
        if capture_location and method == "PUT" and "/entries/" in path and isinstance(json, dict):
            json = {"gps_lat": -7.77, "gps_lon": 35.69, "gps_accuracy_m": 20, **json}
        r = self.client.request(method, path, headers={"Authorization": f"Bearer {self.token(user)}"}, json=json, **kwargs)
        if expect is None:
            assert r.status_code < 300, f"{method} {path} as {user} -> {r.status_code} {r.text}"
        else:
            assert r.status_code == expect, f"{method} {path} as {user} -> {r.status_code} (expected {expect}) {r.text}"
        if r.content and r.headers.get("content-type", "").startswith("application/json"):
            return r.json()
        return r

    def get(self, path, user, **kw):
        return self.call("GET", path, user, **kw)

    def post(self, path, user, json=None, **kw):
        # Payment-review tests start after Regional Finance's timesheet approval,
        # including tests of the payment step's own refusals. 403 cases test who
        # may act. test_finance_timesheet_approval.py uses `call` to test this step.
        if path.endswith("/actions/finance_review") and kw.get("expect") != 403:
            self._approve_finance_timesheet(path.removesuffix("/actions/finance_review"), user)
        # Signing a Payroll month needs every Payroll timesheet in it approved by Regional Finance first;
        # test_finance_bulk_approval.py tests that rule itself with `call`.
        if (path == "/finance/monthly-report/approve" and isinstance(json, dict) and json.get("work_type") == "PAYROLL"
                and kw.get("expect") in (None, 200, 409)):
            self._approve_payroll_month(user, json["month"], json["region_id"])
        if path == "/rates" and isinstance(json, dict):
            json = {"min_days_per_month": 0, **json}  # required of real users; only test_service_targets.py is about it
        # A provider is registered with a TIN and bank details; only test_user_registration_types.py is about that rule.
        if isinstance(json, dict) and path == "/staff":
            json = provider_pay(json)
        elif isinstance(json, dict) and isinstance(json.get("staff"), dict) and path.startswith("/admin/users"):
            json = {**json, "staff": provider_pay(json["staff"])}
        return self.call("POST", path, user, json=json if json is not None else {}, **kw)

    def _approve_finance_timesheet(self, log_path, user):
        log = self.call("GET", log_path, user)
        if "finance_timesheet_approve" in log["available_actions"]:
            self.call("POST", f"{log_path}/actions/finance_timesheet_approve", user,
                      json={"review_confirmed": True, "review_type": log["work_type"]})

    def _approve_payroll_month(self, user, month, region_id):
        listing = self.client.get(f"/finance/bulk-review?work_type=PAYROLL&month={month}&region_id={region_id}",
                                  headers={"Authorization": f"Bearer {self.token(user)}"})
        if listing.status_code != 200:
            return
        ids = [row["work_log_id"] for row in listing.json()["rows"]]
        if not ids:
            return
        # These tests are about signing; approving the timesheets is tested in test_finance_bulk_approval.py.
        from backend.db.session import SessionLocal
        from backend.models import User, WorkLog, utcnow
        with SessionLocal() as session:
            actor = session.query(User).filter_by(username=user).one()
            for log in session.query(WorkLog).filter(WorkLog.id.in_(ids)):
                log.finance_timesheet_approved_by, log.finance_timesheet_approved_at = actor.id, utcnow()
            session.commit()

    def put(self, path, user, json=None, **kw):
        return self.call("PUT", path, user, json=json, **kw)


@pytest.fixture()
def api(client):
    return Api(client)


@pytest.fixture(autouse=True)
def payment_code_skipped(request, monkeypatch):
    """Saving payment details is a setup step in many tests; test_payment_detail_codes.py is the one about the SMS code."""
    if not request.node.get_closest_marker("real_payment_code"):
        from backend.services import payment_detail_codes
        monkeypatch.setattr(payment_detail_codes, "verify", lambda *args, **kwargs: None)


_months = itertools.count()


HCP_DAILY = {"PROJECT": 10000, "GOVERNMENT": 40000}  # the hcp_*_daily_rate settings; hcp1 and hcp2 are Project staff


@contextlib.contextmanager
def facility_staff_type(db, username: str, value):
    """Give a test provider another facility staff type for the duration of a block (None: not yet set)."""
    from backend.models import Staff, User
    staff = db.query(Staff).join(User, User.id == Staff.user_id).filter(User.username == username).one()
    before, staff.facility_staff_type = staff.facility_staff_type, value
    db.commit()
    try:
        yield
    finally:
        db.query(Staff).filter_by(id=staff.id).update({Staff.facility_staff_type: before})
        db.commit()


@pytest.fixture()
def hcp1_government(db):
    """hcp1 as Government facility staff: Services pay 40,000 a day, the amount these tests price their services at."""
    with facility_staff_type(db, "hcp1", "GOVERNMENT"):
        yield


def test_month(n: int) -> tuple[int, int, int]:
    """The n-th past month a test may use, and a week offset for its start day.

    Counting back from three months ago leaves every month back to 2000 (the synthetic staff's assignment start):
    this month and last month are the seeded demo periods, and test_chw_monthly_activities keeps the month before.
    Once every month is used, the count goes round again with periods starting a week later, so dates never repeat."""
    today = date.today()
    first = today.year * 12 + today.month - 1 - 3
    months = first - 2000 * 12 + 1  # months available from three months ago back to January 2000
    lap, step = divmod(n, months)
    index = first - step
    return index // 12, index % 12 + 1, lap


@pytest.fixture()
def period(api, db):
    """A fresh past pay period with DEMO budget lines, so every test has its own work logs and budgets."""
    return make_period(api, db)


@pytest.fixture(autouse=True)
def legacy_workflow_default(monkeypatch):
    """The imported acceptance suite covers legacy records. v2 tests opt in explicitly.

    This changes a Python constant only in the isolated test process; no API or
    runtime environment flag lets clients select the legacy financial pipeline.
    """
    from backend.core import workflow_policy
    monkeypatch.setattr(workflow_policy, "NEW_RECORD_WORKFLOW_VERSION", 1)


def retire_earlier_lap(db, start, end) -> None:
    """The suite has gone round every month once: the earlier test periods of these dates (their tests long finished,
    whatever their label) are archived, so their work does not count as already recorded or towards the week's hours.
    The seeded demo periods are never in range: test months start three months back."""
    from backend.models import PayPeriod
    db.query(PayPeriod).filter(PayPeriod.status != "ARCHIVED", PayPeriod.start_date <= end, PayPeriod.end_date >= start).update(
        {PayPeriod.status: "ARCHIVED"}, synchronize_session=False)
    db.commit()


def make_period(api: Api, db, amounts: dict | None = None) -> dict:
    year, month, lap = test_month(next(_months))
    start = date(year, month, 1)
    # Ordinary test entries start on a Monday; weekend rules are tested explicitly.
    start += timedelta(days=(7 - start.weekday()) % 7 + 7 * lap)
    end = date(year, month, calendar.monthrange(year, month)[1])
    if lap:
        retire_earlier_lap(db, start, end)
    p = api.post("/admin/pay-periods", "central1", {"start_date": str(start), "end_date": str(end), "period_label": f"TEST {start:%b %Y}", "status": "OPEN"})
    amounts = amounts or {}
    from backend.models import ClaimCategory, CSORegionAssignment, Organization

    org = {o.name: o.id for o in db.query(Organization)}
    cat = {c.name: c.id for c in db.query(ClaimCategory)}
    cso_regions = {a.organization_id: a.region_id for a in db.query(CSORegionAssignment).filter_by(is_active=True)}
    for code, org_name, cat_name, user, default in (
        ("DEMO-A-01", "FHI360", "DEMO – PnP activity (Route A)", "fhifin1", 5_000_000),
        ("DEMO-B-01", "DEMO CSO Iringa", "DEMO – Facility payroll (Route B)", "csofin1", 3_000_000),
        ("DEMO-C-01", "DEMO CSO Iringa", "DEMO – Community service (Route C)", "csofin1", 1_000_000),
        ("DEMO-B-01", "DEMO CSO Njombe", "DEMO – Facility payroll (Route B)", "csofin3", 2_000_000),
    ):
        api.post("/budgets/lines", user, {"code": code, "name": code, "organization_id": org[org_name], "category_id": cat[cat_name],
                                         "period_id": p["id"], "region_id": cso_regions.get(org[org_name]),
                                         "allocated_amount": amounts.get((code, org_name), default)})
    return p


def category_id(db, route: str) -> int:
    from backend.models import ClaimCategory

    return db.query(ClaimCategory).filter(ClaimCategory.name.like(f"%(Route {route})")).one().id


ENTRY = {
    "CHW": lambda d: {"activity_key": "appointment_followup", "hours_worked": 8.5, "evidence_text": "Home visits and tracing in the community", "measures": {"clients_followed_up": 5, "ltfu_clients_assigned": 9, "clients_returned_to_care": 1}},
    "DATA_CLERK": lambda d: {"activity_key": "ctc_data", "start_time": "07:30", "end_time": "15:30", "evidence_text": "Updated CTC database and uploaded dataset", "measures": {"ctc_clients_registered": 8, "ctc_visits_updated": 8, "hts_clients_registered": 12, "pharmacy_visits_entered": 8, "ctc_hts_dataset_uploaded": True}},
    "HCP": lambda d: {"activity_key": "index_testing", "start_time": "16:00", "end_time": "18:00", "evidence_text": "Index testing session at OPD", "measures": {"clients_tested_hiv": 6, "clients_tested_index": 6, "hcp_index_appointments": 6, "hcp_index_positive": 1, "clients_tested_positive_new": 1, "hiv_positive_linked_art": 1}},
}


def _complete_activity_entry(code, factory, day):
    """Keep legacy fixture counts while explicitly completing new indicators."""
    from backend.seed import CADRES
    from backend.services.activities import FIELD_SPECS, activity_for

    body = factory(day)
    specs = next(c["fields"] for c in CADRES if c["code"] == code) + FIELD_SPECS[code]
    types = {spec[0]: spec[3] if len(spec) > 3 else "INTEGER" for spec in specs}
    activity = activity_for(code, body["activity_key"])
    values = {key: False if types[key] == "BOOLEAN" else 0 for key in activity["required_fields"]}
    body["measures"] = {**values, **body["measures"]}
    return body


ENTRY = {code: partial(_complete_activity_entry, code, factory) for code, factory in ENTRY.items()}
PROVIDER_CADRE = {"chw1": "CHW", "clerk1": "DATA_CLERK", "hcp1": "HCP", "hcp2": "HCP"}


def draft_log(api: Api, provider: str, period: dict, days: int = 2) -> dict:
    log = api.post("/worklogs", provider, {"period_id": period["id"]})
    start = date.fromisoformat(period["start_date"])
    for i in range(days):
        d = start.replace(day=start.day + i)
        log = api.put(f"/worklogs/{log['id']}/entries/{d}", provider, ENTRY[PROVIDER_CADRE[provider]](d))
    return log


def submit_and_verify(api: Api, provider: str, period: dict, supervisor: str = "supervisor1") -> dict:
    log = draft_log(api, provider, period)
    api.post(f"/worklogs/{log['id']}/actions/submit", provider, {"attest": True})
    return api.post(f"/worklogs/{log['id']}/actions/verify", supervisor, {"expected_version": log["version"]})


def approved_log(api: Api, provider: str, period: dict) -> dict:
    log = submit_and_verify(api, provider, period)
    api.post(f"/worklogs/{log['id']}/otp/confirm", provider, {"code": log["otp"]["dev_otp"]})
    api.post(f"/worklogs/{log['id']}/actions/endorse", "tofficer1", {})
    return api.post(f"/worklogs/{log['id']}/actions/authorize", "rpm1", {})


@pytest.fixture()
def each_timesheet_sms(db):
    """The original way: reviewers get one SMS per timesheet (now off by default in favour of a summary SMS)."""
    from backend.models import SystemSetting
    db.merge(SystemSetting(key="reviewer_sms_each_timesheet", value=True))
    db.commit()
    yield
    row = db.get(SystemSetting, "reviewer_sms_each_timesheet")
    if row:
        db.delete(row)
        db.commit()
