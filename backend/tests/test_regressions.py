"""Defects found by exercising every route: money paths, imports and input the database refuses."""
import os

import pytest

from .conftest import ENTRY, PASSWORD, approved_log, category_id, draft_log, make_period
from .test_claims import _batch_for, _ready

CHW_PHONE = "+255710000101"
BASE = {"funding_source_id": 1, "payor_org_id": 1, "budget_owner": "PAYOR", "origin_channel": "FACILITY", "budget_line_code": None,
        "requires_work_log": True, "is_active": True, "cadre_id": None}


@pytest.fixture()
def categories(api):
    """Make SALARY categories that are switched off afterwards, so they cannot add claims to other tests."""
    made = []

    def make(name, route_id=1, **fields):
        row = {**BASE, "name": name, "form_type": "SALARY", "route_id": route_id, **fields}
        made.append({**row, "id": api.post("/admin/claim-categories", "fhifin1", row)["id"]})
        return made[-1]

    yield make
    for row in made:
        body = {k: v for k, v in row.items() if k != "id"}
        api.put(f"/admin/claim-categories/{row['id']}", "fhifin1", {**body, "is_active": False})


def _chw(db):
    from backend.models import Staff

    return db.query(Staff).filter(Staff.verified_phone == CHW_PHONE).one()


def _set_salary(api, db, amount=250000):
    req = api.call("PATCH", f"/staff/{_chw(db).id}", "central1", json={"changes": {"monthly_salary": amount}, "reason": "Contract"})
    api.post(f"/staff/change-requests/{req['change_request_id']}/decide", "regadmin1", {"approve": True})


def _budget(api, category, period):
    api.post("/budgets/lines", "fhifin1", {"code": f"R{category['id']}", "name": "r", "organization_id": 1, "category_id": category["id"],
                                           "period_id": period["id"], "allocated_amount": 9000000})


def _claims(api, log):
    return api.get(f"/worklogs/{log['id']}", "chw1")["claims"]


# A work log pays one salary
def test_cadre_category_replaces_the_all_cadres_one(api, db, categories):
    _set_salary(api, db)
    general = categories("REG salary all cadres")
    own = categories("REG salary CHW", route_id=2, cadre_id=_chw(db).cadre_id)
    period = make_period(api, db)
    _budget(api, general, period)
    _budget(api, own, period)
    log = approved_log(api, "chw1", period)
    claims = _claims(api, log)
    assert len(claims) == 1
    claim = api.get(f"/claims/{claims[0]['id']}", "fhifin1")
    assert (claim["category_id"], claim["amount"], claim["status"]) == (own["id"], 250000, "AWAITING_APPROVAL")
    assert [line["category"] for line in api.get(f"/worklogs/{log['id']}/estimate", "chw1")["lines"]].count(own["name"]) == 1
    assert general["name"] not in [line["category"] for line in api.get(f"/worklogs/{log['id']}/estimate", "chw1")["lines"]]


def test_a_cadre_cannot_have_two_active_salary_categories(api, db, categories):
    cadre = _chw(db).cadre_id
    first = categories("REG one", cadre_id=cadre)
    row = {**BASE, "name": "REG two", "form_type": "SALARY", "route_id": 1, "cadre_id": cadre}
    api.post("/admin/claim-categories", "fhifin1", row, expect=409)
    second = categories("REG three", cadre_id=None)
    api.put(f"/admin/claim-categories/{second['id']}", "fhifin1", {**row, "name": "REG three"}, expect=409)
    body = {k: v for k, v in first.items() if k != "id"}
    api.put(f"/admin/claim-categories/{first['id']}", "fhifin1", {**body, "name": "REG one renamed"})  # saving itself is no clash


def test_duplicate_salary_categories_from_before_the_check_stop_at_validation(api, db, categories):
    from backend.models import ClaimCategory

    _set_salary(api, db)
    first = categories("REG legacy A")
    second = categories("REG legacy B", cadre_id=_chw(db).cadre_id)
    db.query(ClaimCategory).filter(ClaimCategory.id == second["id"]).update({ClaimCategory.cadre_id: None})
    db.commit()
    period = make_period(api, db)
    _budget(api, first, period)
    log = approved_log(api, "chw1", period)
    claims = _claims(api, log)
    assert len(claims) == 1 and claims[0]["status"] == "VALIDATION_NEEDED"
    assert "Exactly one active SALARY category" in api.get(f"/claims/{claims[0]['id']}", "fhifin1")["exception_reason"]


def test_category_for_another_cadre_shows_an_exception(api, db, period, categories):
    from backend.models import Cadre

    other = db.query(Cadre).filter(Cadre.id != _chw(db).cadre_id).first()
    row = categories("REG other cadre", cadre_id=other.id, form_type="COORDINATION")
    log = approved_log(api, "chw1", period)
    preview = api.post("/claims/preview", "fhifin1", {"work_log_id": log["id"], "category_id": row["id"]})
    assert any("different cadre" in e for e in preview["exceptions"])


# A claim that nobody could route stays reachable
def test_claim_without_a_route_can_be_fixed_by_finance(api, db, categories):
    _set_salary(api, db)
    row = categories("REG no route", route_id=None)
    period = make_period(api, db)
    _budget(api, row, period)
    log = approved_log(api, "chw1", period)
    claim = _claims(api, log)[0]
    assert claim["status"] == "VALIDATION_NEEDED"
    assert claim["id"] in [c["id"] for c in api.get("/claims", "fhifin2")]
    api.get(f"/claims/{claim['id']}", "csofin1", expect=404)
    body = {k: v for k, v in row.items() if k != "id"}
    api.put(f"/admin/claim-categories/{row['id']}", "fhifin1", {**body, "route_id": 1})
    fixed = api.post(f"/claims/{claim['id']}/actions/revalidate", "fhifin2")
    assert (fixed["route_code"], fixed["status"]) == ("A", "AWAITING_APPROVAL")


def test_claim_without_a_route_can_be_cancelled_and_the_log_reopened(api, db, categories):
    _set_salary(api, db)
    categories("REG no route 2", route_id=None)
    log = approved_log(api, "chw1", make_period(api, db))
    claim = _claims(api, log)[0]
    api.post(f"/worklogs/{log['id']}/actions/reopen", "rpm1", {"comment": "Wrong"}, expect=409)
    api.post(f"/claims/{claim['id']}/actions/cancel", "fhifin1", {"comment": "No route"})
    api.post(f"/worklogs/{log['id']}/actions/reopen", "rpm1", {"comment": "Wrong"})


def test_route_c_claim_without_a_cso_goes_to_fhi360_finance(api, db, period):
    from backend.models import PaymentClaim

    body = {"category_id": category_id(db, "C"), "staff_id": _chw(db).id, "period_id": period["id"], "evidence_text": "Outreach",
            "declared_units": {"days": 2, "clients_followed_up": 10}}
    claim = api.post("/claims", "csofin1", body)
    # An assignment with no CSO: the state RPM approval leaves a Route C timesheet in.
    db.query(PaymentClaim).filter(PaymentClaim.id == claim["id"]).update(
        {PaymentClaim.executor_org_id: None, PaymentClaim.payor_org_id: None, PaymentClaim.status: "VALIDATION_NEEDED", PaymentClaim.created_by: api.get("/auth/me", "rpm1")["id"]})
    db.commit()
    assert claim["id"] in [c["id"] for c in api.get("/claims", "fhifin1")]
    api.get(f"/claims/{claim['id']}", "csofin1", expect=404)
    assert api.post(f"/claims/{claim['id']}/actions/cancel", "fhifin1", {"comment": "No CSO assigned"})["status"] == "CANCELLED"


# Closing a pay period
def _set_period_status(api, period, status):
    row = {k: period[k] for k in ("start_date", "end_date", "period_label")}
    api.put(f"/admin/pay-periods/{period['id']}", "central1", {**row, "status": status})


def test_closed_period_freezes_a_draft_but_it_can_still_be_submitted(api, period):
    log = draft_log(api, "chw1", period)
    day = log["entries"][0]["entry_date"]
    _set_period_status(api, period, "CLOSED")
    url = f"/worklogs/{log['id']}"
    detail = api.get(url, "chw1")
    assert detail["can_edit"] is False and "submit" in detail["available_actions"]
    api.put(f"{url}/entries/{day}", "chw1", ENTRY["CHW"](day), expect=409)
    api.call("DELETE", f"{url}/entries/{day}", "chw1", expect=409)
    api.put(url, "chw1", {"period_comment": "Late"}, expect=409)
    assert api.post(f"{url}/actions/submit", "chw1", {"attest": True})["status"] == "PENDING_CTC_VERIFICATION"


def test_reopening_a_period_unfreezes_its_drafts(api, period):
    log = draft_log(api, "chw1", period)
    day = log["entries"][0]["entry_date"]
    _set_period_status(api, period, "CLOSED")
    _set_period_status(api, period, "OPEN")
    assert api.put(f"/worklogs/{log['id']}/entries/{day}", "chw1", ENTRY["CHW"](day))["can_edit"] is True


def test_a_log_returned_after_the_period_closed_can_be_corrected(api, period):
    log = draft_log(api, "chw1", period)
    day = log["entries"][0]["entry_date"]
    url = f"/worklogs/{log['id']}"
    api.post(f"{url}/actions/submit", "chw1", {"attest": True})
    _set_period_status(api, period, "CLOSED")
    api.post(f"{url}/actions/return", "supervisor1", {"comment": "Check the hours"})
    assert api.get(url, "chw1")["can_edit"] is True
    api.put(f"{url}/entries/{day}", "chw1", ENTRY["CHW"](day))
    assert api.post(f"{url}/actions/submit", "chw1", {"attest": True})["status"] == "PENDING_CTC_VERIFICATION"


# Declared units
@pytest.mark.parametrize("units", [{"days": -1}, {"days": 10, "clients_followed_up": -1}])
def test_negative_declared_units_are_refused(api, db, period, units):
    body = {"category_id": category_id(db, "C"), "staff_id": _chw(db).id, "period_id": period["id"], "evidence_text": "Outreach", "declared_units": units}
    api.post("/claims/preview", "csofin1", body, expect=422)
    api.post("/claims", "csofin1", body, expect=422)


def test_negative_units_saved_before_the_check_cannot_be_approved(api, db, period):
    from backend.models import PaymentClaim

    body = {"category_id": category_id(db, "C"), "staff_id": _chw(db).id, "period_id": period["id"], "evidence_text": "Outreach",
            "declared_units": {"days": 2, "clients_followed_up": 10}}
    claim = api.post("/claims", "csofin1", body)
    db.query(PaymentClaim).filter(PaymentClaim.id == claim["id"]).update({PaymentClaim.declared_units: {"days": -1, "clients_followed_up": 100}})
    db.commit()
    api.post(f"/claims/{claim['id']}/actions/verify_community", "verifier1")
    revalidated = api.post(f"/claims/{claim['id']}/actions/revalidate", "csofin1")
    assert revalidated["status"] == "VALIDATION_NEEDED" and "cannot be negative" in revalidated["exception_reason"]


# Budget lines
def test_all_region_budget_lines_cannot_repeat_a_code(api, db, period):
    line = {"code": "REG-DUP", "name": "Dup", "organization_id": 1, "category_id": category_id(db, "A"), "period_id": period["id"], "allocated_amount": 100}
    api.post("/budgets/lines", "fhifin1", line, expect=201)
    api.post("/budgets/lines", "fhifin1", line, expect=409)
    regions = api.get("/admin/regions", "fhifin1")
    api.post("/budgets/lines", "fhifin1", {**line, "region_id": regions[0]["id"]}, expect=201)  # a regional line may share the code


# Imports
ROSTER = "first_name,last_name,phone,cadre,region,start_date\n"


def _roster(api, rows):
    return api.call("POST", "/staff/import", "central1", files={"file": ("roster.csv", ROSTER + rows, "text/csv")}, expect=201)


def test_roster_reports_bad_phones_and_keeps_good_rows(api):
    result = _roster(api, "Bad,Phone,not-a-phone,CHW,Iringa,2023-01-01\nGood,Phone,0799 000 101,CHW,Iringa,2023-01-01\n")
    assert (result["created_count"], result["error_count"]) == (1, 1)
    assert result["errors"][0]["line"] == 2 and "Phone" in result["errors"][0]["error"]
    assert any(s["phone"] == "0799000101" for s in api.get("/staff?search=0799000101", "central1"))


def test_roster_reports_an_over_long_cell_per_row(api):
    result = _roster(api, f"{'n' * 150},Long,+255799000102,CHW,Iringa,2023-01-01\nGood,Row,+255799000103,CHW,Iringa,2023-01-01\n")
    assert (result["created_count"], result["error_count"]) == (1, 1)
    assert result["errors"][0] == {"line": 2, "error": "A value is too long"}


def test_tracker_reports_an_over_long_cell_per_row(api, db, period):
    from backend.models import ClaimCategory

    name = db.get(ClaimCategory, category_id(db, "A")).name
    head = "code,name,category,period_start,region,allocated_amount,external_ref\n"
    rows = f"REG-L1,{'n' * 300},{name},{period['start_date']},,10,\nREG-L2,Fine,{name},{period['start_date']},,10,\n"
    result = api.call("POST", "/budgets/tracker/import", "fhifin1", files={"file": ("t.csv", head + rows, "text/csv")})
    assert (result["success_count"], result["error_count"], result["sync_status"]) == (1, 1, "PARTIAL")


# Operations
def test_health_is_503_when_the_database_is_down(client):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.db.session import get_db
    from backend.main import app

    broken = sessionmaker(bind=create_engine("postgresql+psycopg2://x:y@127.0.0.1:1/z"))

    def down():
        with broken() as session:
            yield session

    app.dependency_overrides[get_db] = down
    try:
        response = client.get("/health")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503 and response.json()["status"] == "unhealthy"
    assert client.get("/health").status_code == 200


def test_missing_proof_file_is_404(api, db, period):
    from backend.core import config
    from backend.models import PaymentProof

    log = approved_log(api, "clerk1", period)
    claim = api.post("/claims", "fhifin1", {"work_log_id": log["id"], "category_id": category_id(db, "B")})
    _ready(api, claim["id"], "fhifin1", "fhifin2")
    batch = _batch_for(api, "fhifin1", "B", claim["id"])
    api.post(f"/batches/{batch['id']}/hand-off", "fhifin1")
    api.post(f"/batches/{batch['id']}/receive", "csofin1")
    proof = api.call("POST", f"/claims/{claim['id']}/proofs", "csofin1", files={"file": ("p.pdf", b"%PDF-1.4 x", "application/pdf")})["proofs"][0]
    os.remove(os.path.join(config.UPLOAD_DIR, db.get(PaymentProof, proof["id"]).storage_key))
    api.get(f"/claims/{claim['id']}/proofs/{proof['id']}", "csofin1", expect=404)


# Input the database refuses is a clear error, not a server error
def test_nul_characters_are_refused(api, client):
    assert client.post("/auth/login", data={"username": "a\x00b", "password": "x"}).status_code == 422
    api.get("/staff?search=%00", "central1", expect=422)


def test_passwords_over_72_bytes_are_refused(api, db):
    long = "é" * 50  # 50 characters, 100 bytes
    user = {"username": "reg_user", "full_name": "Reg", "phone": "+255799000104", "roles": ["RPM"]}
    api.post("/admin/users", "admin", {**user, "password": long}, expect=422)
    created = api.post("/admin/users", "admin", {**user, "password": PASSWORD}, expect=201)
    api.post(f"/admin/users/{created['id']}/reset-password", "admin", {"new_password": long}, expect=422)
    api.post("/auth/change-password", "chw1", {"current_password": PASSWORD, "new_password": long}, expect=422)
    api.post(f"/staff/{_chw(db).id}/login", "admin", {"username": "reg_login", "temporary_password": long}, expect=422)


@pytest.mark.parametrize("path", ["/admin/sms-outbox?limit=-1", "/admin/audit-events?limit=0"])
def test_log_limits_must_be_positive(api, path):
    api.get(path, "admin", expect=422)


def test_config_id_must_be_a_number(api):
    api.put("/admin/organizations/abc", "central1", {"name": "x", "type": "CSO", "is_active": True}, expect=404)


@pytest.mark.parametrize("field", ["cadre_id", "region_id", "category_id"])
def test_rate_rule_with_an_unknown_reference_is_refused(api, db, field):
    rule = {"category_id": category_id(db, "A"), "component_name": "x", "unit_type": "FIXED", "rate_value": 1, "effective_start_date": "2024-01-01"}
    api.post("/admin/rate-rules", "fhifin1", {**rule, field: 999999}, expect=422)


def test_values_too_large_for_their_column_are_refused(api, db, period):
    api.post("/admin/organizations", "central1", {"name": "n" * 300, "type": "CSO"}, expect=422)
    api.post("/admin/rate-rules", "fhifin1", {"category_id": category_id(db, "A"), "component_name": "x", "unit_type": "FIXED", "rate_value": 1e20,
                                              "effective_start_date": "2024-01-01"}, expect=422)
    api.post("/budgets/lines", "fhifin1", {"code": "REG-BIG", "name": "b", "organization_id": 1, "category_id": category_id(db, "A"),
                                           "period_id": period["id"], "allocated_amount": "1e20"}, expect=422)


@pytest.mark.parametrize("literal", ["NaN", "Infinity"])
def test_measures_must_be_finite(api, client, period, literal):
    log = draft_log(api, "clerk1", period, days=0)
    body = '{"start_time":"08:00","end_time":"10:00","measures":{"ctc_clients_registered":%s}}' % literal
    headers = {"Authorization": f"Bearer {api.token('clerk1')}", "Content-Type": "application/json"}
    assert client.put(f"/worklogs/{log['id']}/entries/{period['start_date']}", content=body, headers=headers).status_code == 422


def test_gps_accuracy_out_of_range_is_refused(api, period):
    log = draft_log(api, "clerk1", period, days=0)
    entry = {**ENTRY["DATA_CLERK"](None), "gps_lat": -7.7, "gps_lon": 35.6, "gps_accuracy_m": 1e9}
    api.put(f"/worklogs/{log['id']}/entries/{period['start_date']}", "clerk1", entry, expect=422)


# Users screen
def test_admin_edits_a_users_details(api):
    created = api.post("/admin/users", "admin", {"username": "reg_edit", "password": PASSWORD, "full_name": "Before", "phone": "+255799000105", "roles": ["RPM"]}, expect=201)
    saved = api.put(f"/admin/users/{created['id']}", "admin", {"full_name": "After", "phone": "+255799000106", "email": None, "preferred_language": "en"})
    assert (saved["full_name"], saved["phone"], saved["preferred_language"]) == ("After", "+255799000106", "en")
