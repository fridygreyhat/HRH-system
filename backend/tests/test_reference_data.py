"""Everything the forms and payments are built on: cadres, activities, services, locations, and each one end to end."""
import csv
import itertools
from datetime import date

import pytest

from backend.seed import CADRES, LOCATIONS_CSV, SERVICES

from .conftest import ENTRY, PASSWORD, approved_log, category_id, make_period

PROVIDERS = {"CHW": "chw1", "DATA_CLERK": "clerk1", "HCP": "hcp1"}
SALARY = 200000
_runs = itertools.count(1)
BASE = {"funding_source_id": 1, "payor_org_id": 1, "budget_owner": "PAYOR", "origin_channel": "FACILITY", "budget_line_code": None,
        "requires_work_log": True, "is_active": True, "cadre_id": None}


@pytest.fixture()
def paid_categories(api):
    """An active timesheet and services category, switched off afterwards so they add no claims to other tests."""
    suffix = next(_runs)  # category names are unique, and each test gets its own pair
    rows = [{**BASE, "name": f"REF {form} {suffix}", "form_type": form, "route_id": 1} for form in ("SALARY", "SERVICES")]
    made = [{**row, "id": api.post("/admin/claim-categories", "fhifin1", row)["id"]} for row in rows]
    yield made
    for row in made:
        api.put(f"/admin/claim-categories/{row['id']}", "fhifin1", {**{k: v for k, v in row.items() if k != "id"}, "is_active": False})


def _review(api, log_id, provider, ctc="supervisor1", endorser="facilityic1", officer="tofficer1", rpm="rpm1", endorse=False):
    """Submit, then every approval step in order."""
    url = f"/worklogs/{log_id}"
    api.post(f"{url}/actions/submit", provider, {"attest": True})
    verified = api.post(f"{url}/actions/verify", ctc)
    api.post(f"{url}/otp/confirm", provider, {"code": verified["otp"]["dev_otp"]})
    if endorse:
        api.post(f"{url}/actions/facility_endorse", endorser, {"comment": "Facility records checked"})
    api.post(f"{url}/actions/endorse", officer)
    return api.post(f"{url}/actions/authorize", rpm)


def _claims_by_form(api, log, user="fhifin1"):
    forms = {c["id"]: c["form_type"] for c in api.get("/admin/claim-categories", user)}
    claims = [api.get(f"/claims/{c['id']}", user) for c in log["claims"]]
    return {forms[c["category_id"]]: c for c in claims}


def test_the_three_cadres_carry_every_row_of_their_form(api):
    cadres = {c["code"]: c for c in api.get("/admin/cadres", "chw1")}
    assert set(cadres) >= {spec["code"] for spec in CADRES}
    for spec in CADRES:
        fields = {f["key"]: f for f in cadres[spec["code"]]["fields"]}
        assert cadres[spec["code"]]["hours_mode"] == spec["hours_mode"]
        for key, label_en, label_sw, *field_type in spec["fields"]:
            assert (fields[key]["label_en"], fields[key]["label_sw"]) == (label_en, label_sw)
            assert fields[key]["field_type"] == (field_type[0] if field_type else "INTEGER") and not fields[key]["is_service"]


def test_every_service_is_on_every_cadre(api):
    cadres = api.get("/admin/cadres", "chw1")
    services = {s["key"]: s for s in api.get("/admin/services", "chw1")}
    for key, label_en, label_sw in SERVICES:
        assert (services[key]["label_en"], services[key]["label_sw"]) == (label_en, label_sw)
        assert services[key]["cadre_ids"] == sorted(c["id"] for c in cadres)


def test_every_region_district_and_ward_is_available(api):
    regions = {r["id"]: r["name"] for r in api.get("/admin/regions", "chw1")}
    districts = {d["id"]: (regions[d["region_id"]], d["name"]) for d in api.get("/admin/districts", "chw1")}
    served = {(*districts[w["district_id"]], w["name"]) for w in api.get("/admin/wards", "chw1")}
    with open(LOCATIONS_CSV, encoding="utf-8") as f:
        expected = {(r["region"], r["district"], r["ward"]) for r in csv.DictReader(f)}
    assert len(expected) == 3644 and len({r for r, _, _ in expected}) == 31
    assert expected - served == set()


@pytest.mark.parametrize("code", list(PROVIDERS))
def test_every_activity_and_service_reaches_the_timesheet_and_its_claims(api, db, paid_categories, code):
    salary_category, services_category = paid_categories
    provider = PROVIDERS[code]
    period = make_period(api, db)
    staff_id = api.get("/auth/me", provider)["staff"]["id"]
    change = api.call("PATCH", f"/staff/{staff_id}", "central1", json={"changes": {"monthly_salary": SALARY}, "reason": "Contract"})
    api.post(f"/staff/change-requests/{change['change_request_id']}/decide", "regadmin1", {"approve": True})
    for category in paid_categories:
        api.post("/budgets/lines", "fhifin1", {"code": f"REF-{category['id']}", "name": "r", "organization_id": 1, "category_id": category["id"],
                                               "period_id": period["id"], "allocated_amount": 9000000})
    expected_pay = 0
    log = api.post("/worklogs", provider, {"period_id": period["id"]})
    fields = log["cadre"]["fields"]
    measures = {f["key"]: True if f["field_type"] == "BOOLEAN" else n for n, f in enumerate(fields, start=1)}
    for n, (key, _, _) in enumerate(SERVICES, start=1):
        rule = api.post("/admin/rate-rules", "fhifin1", {"category_id": services_category["id"], "component_name": f"{key} {code}", "unit_type": "PER_UNIT",
                                                         "measure_key": key, "rate_value": 100 * n, "effective_start_date": "2015-01-01"})
        api.post(f"/admin/rate-rules/{rule['id']}/approve", "rpm1")
        expected_pay += 100 * n * measures[key]
    day = date.fromisoformat(period["start_date"])
    saved = api.put(f"/worklogs/{log['id']}/entries/{day}", provider, {**ENTRY[code](day), "measures": measures})
    assert saved["totals"]["measures"] == {k: int(v) for k, v in measures.items()}

    approved = _review(api, log["id"], provider, endorse=code == "HCP")
    assert approved["status"] == "APPROVED"
    frozen = api.get(f"/worklogs/{log['id']}/versions/{approved['confirmed_version']}", provider)["snapshot"]
    assert set(frozen["entries"][0]["measures"]) == set(measures)

    claims = _claims_by_form(api, approved)
    assert (claims["SALARY"]["amount"], claims["SALARY"]["status"]) == (SALARY, "AWAITING_APPROVAL")
    assert (claims["SERVICES"]["amount"], claims["SERVICES"]["status"]) == (expected_pay, "AWAITING_APPROVAL")
    assert {c["measure_key"] for c in claims["SERVICES"]["components"]} == {key for key, _, _ in SERVICES}
    trace = api.get(f"/claims/{claims['SERVICES']['id']}/trace", "fhifin1")["summary"]
    assert trace["all_reconcile"] is True and trace["all_match_confirmed_version"] is True


def test_every_region_runs_a_log_through_to_regional_rates_and_budgets(api, db, paid_categories):
    """One provider per region, cadres in turn: each is priced from its own region's rate and budget line."""
    from backend.models import User

    salary_category, services_category = paid_categories
    period = make_period(api, db)
    regions = api.get("/admin/regions", "central1")
    regions = [r for r in regions if not r["name"].startswith("Route ")]
    districts, wards = api.get("/admin/districts", "central1"), api.get("/admin/wards", "central1")
    cadres = {c["code"]: c for c in api.get("/admin/cadres", "central1")}
    codes = list(PROVIDERS)
    placed = []
    for n, region in enumerate(regions):
        district = next(d for d in districts if d["region_id"] == region["id"])
        ward = next(w for w in wards if w["district_id"] == district["id"])
        code = codes[n % len(codes)]
        staff = api.post("/staff", "central1", {
            "cadre_id": cadres[code]["id"], "first_name": "Region", "last_name": f"Worker {n}", "verified_phone": f"+2557980{n:05d}", "monthly_salary": SALARY + n,
            "employment_start_date": "2015-01-01", "assignment": {"region_id": region["id"], "district_id": district["id"], "ward_id": ward["id"], "facility_name": f"REF Facility {n}"},
        }, expect=201)
        assert staff["current_assignment"]["region"] == region["name"] and staff["current_assignment"]["ward"] == ward["name"]
        api.post(f"/staff/{staff['id']}/login", "admin", {"username": f"ref_worker_{n}", "temporary_password": PASSWORD}, expect=201)
        placed.append((n, region, code, f"ref_worker_{n}", staff["current_assignment"]["facility_id"]))

    def reviewer(name, role, phone, scopes, **extra):
        api.post("/admin/users", "admin", {"username": name, "password": PASSWORD, "full_name": name, "phone": phone, "roles": [role], "scopes": scopes, **extra}, expect=201)

    in_facilities = [{"facility_id": facility} for *_, facility in placed]
    in_regions = [{"region_id": region["id"]} for _, region, *_ in placed]
    reviewer("ref_ctc", "SUPERVISOR", "+255798100001", in_facilities)
    reviewer("ref_fic", "FACILITY_IN_CHARGE", "+255798100002", in_facilities)
    reviewer("ref_to", "TECHNICAL_OFFICER", "+255798100003", in_regions, review_cadre_ids=[c["id"] for c in cadres.values()])
    reviewer("ref_rpm", "RPM", "+255798100004", in_regions)
    db.query(User).filter(User.username.like("ref_%")).update({User.must_change_password: False}, synchronize_session=False)
    db.commit()

    for n, region, code, provider, _ in placed:
        for category in paid_categories:
            api.post("/budgets/lines", "fhifin1", {"code": f"REF-{category['id']}-{n}", "name": "r", "organization_id": 1, "category_id": category["id"],
                                                   "period_id": period["id"], "region_id": region["id"], "allocated_amount": 9000000})
        rule = api.post("/admin/rate-rules", "fhifin1", {"category_id": services_category["id"], "component_name": f"SNS {n}", "unit_type": "PER_UNIT", "region_id": region["id"],
                                                         "measure_key": "svc_sns_testing", "rate_value": 1000 + n, "effective_start_date": "2015-01-01"})
        api.post(f"/admin/rate-rules/{rule['id']}/approve", "ref_rpm")
        log = api.post("/worklogs", provider, {"period_id": period["id"]})
        day = date.fromisoformat(period["start_date"])
        entry = ENTRY[code](day)
        api.put(f"/worklogs/{log['id']}/entries/{day}", provider, {**entry, "measures": {**entry["measures"], "svc_sns_testing": 2}})
        approved = _review(api, log["id"], provider, ctc="ref_ctc", endorser="ref_fic", officer="ref_to", rpm="ref_rpm", endorse=code == "HCP")
        claims = _claims_by_form(api, approved)
        assert (claims["SALARY"]["amount"], claims["SERVICES"]["amount"]) == (SALARY + n, 2 * (1000 + n)), region["name"]
        assert claims["SERVICES"]["budget_line"]["code"] == f"REF-{services_category['id']}-{n}", region["name"]
        assert claims["SERVICES"]["exception_reason"] is None, region["name"]


def test_lowercase_form_type_still_creates_timesheet_claims(api):
    row = {**BASE, "name": "REF lowercase", "form_type": " salary ", "route_id": 1, "is_active": False}
    assert api.post("/admin/claim-categories", "fhifin1", row, expect=201)["form_type"] == "SALARY"


def test_without_categories_approval_creates_no_claim_and_finance_can_prepare_one_later(api, db, period):
    """Nothing is seeded: until FHI360 Finance adds a SALARY category, an approved log waits to be claimed by hand."""
    log = approved_log(api, "clerk1", period)
    assert log["status"] == "APPROVED" and log["claims"] == []
    assert log["id"] in [row["id"] for row in api.get("/claims/eligible-worklogs", "fhifin1")]
    assert api.post("/claims", "fhifin1", {"work_log_id": log["id"], "category_id": category_id(db, "B")})["status"] == "DRAFT"
