"""Every route, from the outside: who may reach it, what bad ids do, and that each works as the frontend calls it."""
import io
import re

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from .conftest import PASSWORD, approved_log, category_id, draft_log, make_period
from .test_claims import _batch_for, _ready

# Adding a route to this list is a decision: everything else must demand a valid token.
PUBLIC = {"GET /", "GET /meta", "GET /health", "POST /auth/login", "GET /worklogs/statuses", "GET /claims/statuses", "GET /staff/import-template"}
# Reference data any signed-in user may read.
SHARED_CONFIG = {"organizations", "regions", "clusters", "districts", "wards", "facilities", "community-areas", "sections", "pay-periods",
                 "funding-sources", "claim-categories", "payment-routes", "roles", "cadres", "services"}
# Reachable by a provider, limited to their own records by the query.
PROVIDER_LISTS = {"GET /auth/me", "GET /worklogs", "GET /claims", "GET /staff"}
ENDS_SESSION = {"POST /auth/logout", "POST /auth/change-password"}


@pytest.fixture()
def raw(client):
    """A client that reports a server error as a 500 response, so a sweep can name every failing route."""
    from backend.main import app

    return TestClient(app, raise_server_exceptions=False)


def _operations() -> list[tuple[str, str]]:
    from backend.main import app

    return sorted((method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item)


def _url(path: str, value: str) -> str:
    path = path.replace("{entry_date}", "2023-01-01").replace("{fmt}", "csv").replace("{key}", "x")
    return re.sub(r"\{[^}]+\}", value, path)


def _bearer(api, user: str) -> dict:
    return {"Authorization": f"Bearer {api.token(user)}"}


def test_only_the_listed_routes_are_public(raw):
    refused = {}
    for method, path in _operations():
        if f"{method} {path}" in PUBLIC:
            continue
        for headers in ({}, {"Authorization": "Bearer garbage"}):
            status = raw.request(method, _url(path, "1"), json={}, headers=headers).status_code
            if status != 401:
                refused[f"{method} {path}"] = status
    assert refused == {}


def test_a_provider_reaches_nothing_beyond_their_own_records(raw, api):
    """Unknown ids, so nothing changes: role checks answer 403 and scoped lookups 404 before any work is done."""
    reached = {}
    for method, path in _operations():
        name = f"{method} {path}"
        section = path.split("/")[2] if path.startswith("/admin/") else None
        if name in PUBLIC | PROVIDER_LISTS | ENDS_SESSION or (method == "GET" and section in SHARED_CONFIG):
            continue
        status = raw.request(method, _url(path, "999999"), json={}, headers=_bearer(api, "chw1")).status_code
        if status < 300 or status >= 500:
            reached[name] = status
    assert reached == {}


def test_a_provider_reads_only_their_own_staff_record(api, db):
    from backend.models import Staff

    mine = api.get("/auth/me", "chw1")["staff"]["id"]
    api.get(f"/staff/{mine}", "chw1")
    api.get(f"/staff/{db.query(Staff).filter(Staff.id != mine).first().id}", "chw1", expect=404)


@pytest.mark.parametrize("value", ["0", "-1", "2147483648", "99999999999999999999", "abc"])
def test_bad_ids_never_cause_a_server_error(raw, api, value):
    failed = {}
    for method, path in _operations():
        if "{" in path and not path.startswith("/auth"):
            status = raw.request(method, _url(path, value), json={}, headers=_bearer(api, "admin")).status_code
            if status >= 500:
                failed[f"{method} {path}"] = status
    assert failed == {}


@pytest.mark.parametrize("path", ["/", "/meta", "/worklogs/statuses", "/claims/statuses", "/staff/import-template"])
def test_public_reads(client, path):
    assert client.get(path).status_code == 200


def test_health_reports_a_connected_database(client):
    assert client.get("/health").json() == {"status": "healthy", "database": "connected"}


def test_api_docs_are_off_by_default(client):
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


def test_cors_allows_only_configured_origins(client):
    preflight = {"Access-Control-Request-Method": "GET"}
    allowed = client.options("/auth/me", headers={"Origin": "http://localhost:3000", **preflight})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in client.options("/auth/me", headers={"Origin": "http://evil.example", **preflight}).headers


# What each role's pages load (frontend App.tsx and Admin.tsx). Every one must answer 200 for that role.
CONFIG_LISTS = [f"/admin/{name}" for name in ("organizations", "regions", "clusters", "districts", "wards", "facilities", "community-areas",
                                              "sections", "pay-periods", "funding-sources", "claim-categories", "payment-routes", "cadres", "services")]
FINANCE = {"FHI360_FINANCE", "CSO_FINANCE"}
PAGE_LOADS = [
    ({"OVERSIGHT", "RPM", "TECHNICAL_OFFICER", "SUPERVISOR", "CENTRAL_ADMIN", "REGIONAL_ADMIN"} | FINANCE, ["/admin/pay-periods", "/admin/regions", "/admin/cadres", "/dashboard"]),
    ({"PROVIDER"}, ["/worklogs?mine=true", "/admin/pay-periods"]),
    ({"SUPERVISOR", "FACILITY_IN_CHARGE", "TECHNICAL_OFFICER", "RPM", "OVERSIGHT", "COMMUNITY_VERIFIER"} | FINANCE, ["/worklogs?queue=true", "/worklogs"]),
    ({"SUPERVISOR", "FACILITY_IN_CHARGE"}, ["/admin/my-facilities"]),
    ({"RPM", "OVERSIGHT", "COMMUNITY_VERIFIER", "PROVIDER"} | FINANCE, ["/admin/pay-periods", "/claims"]),
    ({"OVERSIGHT"} | FINANCE, ["/batches"]),
    ({"CSO_FINANCE"}, ["/claims", "/batches", "/budgets/lines"]),
    ({"RPM", "OVERSIGHT"} | FINANCE, ["/budgets/lines", "/admin/pay-periods", "/admin/rate-rules"]),
    ({"FHI360_FINANCE", "OVERSIGHT"}, ["/budgets/sync-logs"]),
    ({"CENTRAL_ADMIN", "REGIONAL_ADMIN", "SYSTEM_ADMIN", "OVERSIGHT"} | FINANCE, ["/staff", "/admin/cadres"]),
    ({"CENTRAL_ADMIN", "REGIONAL_ADMIN", "CSO_FINANCE"}, ["/staff/change-requests?status=PENDING"]),
    ({"CENTRAL_ADMIN", "REGIONAL_ADMIN"}, ["/staff/imports", "/staff/import-template"]),
    ({"SYSTEM_ADMIN", "CENTRAL_ADMIN", "RPM", "OVERSIGHT"} | FINANCE, CONFIG_LISTS),
    ({"SYSTEM_ADMIN"}, ["/admin/users", "/admin/roles", "/admin/unlinked-staff"]),
    ({"SYSTEM_ADMIN", "OVERSIGHT"}, ["/admin/settings", "/admin/sms-outbox", "/admin/audit-events?limit=200"]),
    ({"RPM", "OVERSIGHT", "SYSTEM_ADMIN"}, ["/admin/sms-templates"]),
]
ROLE_USERS = {"chw1": "PROVIDER", "supervisor1": "SUPERVISOR", "facilityic1": "FACILITY_IN_CHARGE", "tofficer1": "TECHNICAL_OFFICER", "rpm1": "RPM",
              "verifier1": "COMMUNITY_VERIFIER", "fhifin1": "FHI360_FINANCE", "csofin1": "CSO_FINANCE", "oversight1": "OVERSIGHT",
              "central1": "CENTRAL_ADMIN", "regadmin1": "REGIONAL_ADMIN"}


def _assert_pages_load(raw, api, user: str, role: str | None) -> None:
    paths = {p for roles, listed in PAGE_LOADS if role is None or role in roles for p in listed}
    failed = {p: s for p in sorted(paths) if (s := raw.get(p, headers=_bearer(api, user)).status_code) != 200}
    assert failed == {}


@pytest.mark.parametrize("user,role", ROLE_USERS.items())
def test_every_role_can_load_its_pages(raw, api, user, role):
    _assert_pages_load(raw, api, user, role)


def test_a_super_admin_can_load_every_page(raw, api):
    _assert_pages_load(raw, api, "admin", None)


def test_a_system_admin_can_load_their_pages(raw, api, db):
    from backend.models import User

    api.post("/admin/users", "admin", {"username": "route_sysadmin", "password": PASSWORD, "full_name": "Sys", "phone": "+255799000201", "roles": ["SYSTEM_ADMIN"]}, expect=201)
    db.query(User).filter(User.username == "route_sysadmin").update({User.must_change_password: False})
    db.commit()
    _assert_pages_load(raw, api, "route_sysadmin", "SYSTEM_ADMIN")


# Configuration tables, sent as the frontend sends them: every column, blanks as null.
def _create_and_update(api, user, path, row, changed):
    created = api.post(path, user, row, expect=201)
    saved = api.put(f"{path}/{created.get('id', row.get('code'))}", user, {**row, **changed})
    assert all(saved[k] == v for k, v in changed.items())
    return created


def test_geography_and_organizations_can_be_created_and_edited(api):
    admin = "central1"
    _create_and_update(api, admin, "/admin/organizations", {"name": "Route CSO", "code": "ROUTE", "type": "CSO", "is_active": True}, {"name": "Route CSO 2"})
    region = _create_and_update(api, admin, "/admin/regions", {"name": "Route Region"}, {"name": "Route Region 2"})
    cluster = _create_and_update(api, admin, "/admin/clusters", {"name": "Route Cluster", "region_id": region["id"]}, {"name": "Route Cluster 2"})
    district = _create_and_update(api, admin, "/admin/districts", {"name": "Route District", "region_id": region["id"]}, {"name": "Route District 2"})
    ward = _create_and_update(api, admin, "/admin/wards", {"name": "Route Ward", "district_id": district["id"]}, {"name": "Route Ward 2"})
    _create_and_update(api, admin, "/admin/facilities", {"name": "Route Facility", "ward_id": ward["id"], "cluster_id": cluster["id"], "facility_type": "PUBLIC",
                                                         "geofence_lat": -7.77, "geofence_lon": 35.69, "geofence_radius_meters": 300, "is_active": True}, {"name": "Route Facility 2"})
    _create_and_update(api, admin, "/admin/community-areas", {"name": "Route Area", "district_id": district["id"], "ward_id": ward["id"], "geofence_lat": None,
                                                              "geofence_lon": None, "geofence_radius_meters": None}, {"name": "Route Area 2"})
    _create_and_update(api, admin, "/admin/sections", {"code": "ROUTE", "name": "Route"}, {"name": "Route 2"})


def test_finance_configuration_can_be_created_and_edited(api):
    source = _create_and_update(api, "fhifin1", "/admin/funding-sources", {"code": "ROUTE", "name": "Route"}, {"name": "Route 2"})
    _create_and_update(api, "fhifin1", "/admin/claim-categories", {
        "name": "Route category", "form_type": "COORDINATION", "cadre_id": None, "route_id": 1, "funding_source_id": source["id"], "payor_org_id": 1, "budget_owner": "PAYOR",
        "origin_channel": "FACILITY", "budget_line_code": None, "requires_work_log": True, "is_active": True}, {"is_active": False})


def test_a_pay_period_can_be_edited(api, period):
    row = {k: period[k] for k in ("start_date", "end_date", "status")}
    assert api.put(f"/admin/pay-periods/{period['id']}", "central1", {**row, "period_label": "Renamed"})["period_label"] == "Renamed"


def test_cadre_forms_can_be_edited(api):
    cadre = api.get("/admin/cadres", "central1")[0]
    keep = ("name", "form_title", "uses_facility_geofence", "requires_facility_endorsement", "technical_reviewer_title", "uses_section", "occupation_options", "is_active")
    assert api.put(f"/admin/cadres/{cadre['id']}", "central1", {k: cadre[k] for k in keep})["name"] == cadre["name"]
    field = {"key": "route_field", "label_en": "Route", "label_sw": None, "field_type": "INTEGER", "sort_order": 999, "is_active": False}
    api.post(f"/admin/cadres/{cadre['id']}/fields", "central1", field, expect=201)
    assert api.put(f"/admin/cadres/{cadre['id']}/fields/route_field", "central1", {**field, "label_en": "Route 2"})["label_en"] == "Route 2"


def test_user_account_lifecycle(api):
    user = api.post("/admin/users", "admin", {"username": "route_user", "password": PASSWORD, "full_name": "Route", "phone": "+255799000202", "roles": ["RPM"]}, expect=201)
    region = api.get("/admin/regions", "admin")[0]["id"]
    scoped = api.put(f"/admin/users/{user['id']}/scopes", "admin", {"scopes": [{"region_id": region}], "reason": "Assigned"})
    assert [s["region_id"] for s in scoped["scopes"]] == [region]
    assert api.post(f"/admin/users/{user['id']}/deactivate", "admin")["is_active"] is False
    assert api.post(f"/admin/users/{user['id']}/reactivate", "admin")["is_active"] is True


def test_staff_login_and_exit(api, client):
    region = next(r for r in api.get("/admin/regions", "central1") if r["name"] == "Iringa")
    cadre = api.get("/admin/cadres", "central1")[0]
    staff = api.post("/staff", "central1", {"cadre_id": cadre["id"], "first_name": "Route", "last_name": "Worker", "verified_phone": "+255799000203",
                                            "employment_start_date": "2023-01-01", "assignment": {"region_id": region["id"]}}, expect=201)
    api.post(f"/staff/{staff['id']}/login", "admin", {"username": "route_worker", "temporary_password": PASSWORD}, expect=201)
    assert client.post("/auth/login", data={"username": "route_worker", "password": PASSWORD}).json()["must_change_password"] is True
    exited = api.post(f"/staff/{staff['id']}/exit", "central1", {"end_date": "2023-06-30", "reason": "Contract ended"})
    assert (exited["status"], exited["employment_end_date"]) == ("EXITED", "2023-06-30")


def test_language_can_be_changed(api):
    assert api.put("/auth/me/language", "chw1", {"preferred_language": "en"})["preferred_language"] == "en"
    assert api.get("/auth/me", "chw1")["preferred_language"] == "en"
    api.put("/auth/me/language", "chw1", {"preferred_language": "sw"})


def test_a_draft_header_and_entries_can_be_edited(api, period):
    log = draft_log(api, "chw1", period)
    assert api.put(f"/worklogs/{log['id']}", "chw1", {"period_comment": "Short month"})["period_comment"] == "Short month"
    day = log["entries"][0]["entry_date"]
    assert len(api.call("DELETE", f"/worklogs/{log['id']}/entries/{day}", "chw1")["entries"]) == len(log["entries"]) - 1


def test_an_active_rate_rule_can_be_retired(api, db):
    rule = api.post("/admin/rate-rules", "fhifin1", {"category_id": category_id(db, "A"), "component_name": "Route rule", "unit_type": "FIXED", "rate_value": 1,
                                                     "effective_start_date": "2010-01-01", "effective_end_date": "2010-06-30"})
    api.post(f"/admin/rate-rules/{rule['id']}/approve", "rpm1")
    retired = api.post(f"/admin/rate-rules/{rule['id']}/retire", "fhifin1", {"effective_end_date": "2010-03-31", "reason": "Replaced"})
    assert retired["effective_end_date"] == "2010-03-31"


def test_eligible_work_logs_list_approved_logs(api, period):
    log = approved_log(api, "clerk1", period)
    assert log["id"] in [row["id"] for row in api.get("/claims/eligible-worklogs", "fhifin1")]


def test_a_batch_downloads_as_csv_and_xlsx(api, db):
    period = make_period(api, db)
    log = approved_log(api, "hcp1", period)
    claim = api.post("/claims", "fhifin1", {"work_log_id": log["id"], "category_id": category_id(db, "B")})
    _ready(api, claim["id"], "fhifin1", "fhifin2")
    batch = _batch_for(api, "fhifin1", "B", claim["id"])
    url = f"/batches/{batch['id']}/export"
    assert api.get(f"{url}.csv", "fhifin1").text.startswith("batch,claim_id")
    assert load_workbook(io.BytesIO(api.get(f"{url}.xlsx", "fhifin1").content)).active.max_row >= 2
    api.get(f"{url}.pdf", "fhifin1", expect=404)


def test_parallel_requests_create_one_work_log(api, db):
    import threading

    from backend.main import app

    period = make_period(api, db)
    headers = _bearer(api, "hcp2")
    statuses = []

    def create():
        statuses.append(TestClient(app, raise_server_exceptions=False).post("/worklogs", json={"period_id": period["id"]}, headers=headers).status_code)

    threads = [threading.Thread(target=create) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(statuses) == [201, 409, 409, 409, 409, 409]
