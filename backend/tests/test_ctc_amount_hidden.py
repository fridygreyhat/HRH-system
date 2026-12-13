"""The CTC In-Charge confirms that Services work happened; what the provider is paid is for Finance only.

The amount is left out of everything the server sends the CTC In-Charge, not just hidden on screen."""
from .test_fixed_daily_services import daily_rate, service_measures
from .test_ctc_facility_approval import no_provider_sms  # noqa: F401 (autouse fixture: no SMS code step)
from .test_v22_finance import route_log, v22  # noqa: F401 (fixture)


def _money_free(snapshot):
    assert "rate_value" not in snapshot and "currency" not in snapshot
    assert all("rate_value" not in extra["activity"] for extra in snapshot.get("additional_services") or [])


def test_ctc_in_charge_never_receives_a_services_amount(api, db, period, v22):
    rates = [daily_rate(api, db, period, "chw1", amount) for amount in (100, 250)]
    log = api.post("/worklogs", "chw1", {"period_id": period["id"], "work_type": "SERVICES"})
    log = api.put(f"/worklogs/{log['id']}/entries/{period['start_date']}", "chw1", {
        "activity_key": rates[0]["key"], "hours_worked": 4, "start_time": "08:00", "end_time": "12:00",
        "measures": service_measures(rates[0]),
        "additional_services": [{"activity_key": rates[1]["key"], "measures": service_measures(rates[1])}],
    })
    assert float(log["financial_preview"]["total"]) == 250  # the provider still sees their estimate

    # While it waits for the CTC In-Charge: the timesheet without any amount.
    api.post(f"/worklogs/{log['id']}/actions/submit", "chw1", {"attest": True})
    waiting = api.get(f"/worklogs/{log['id']}", "supervisor1")
    assert "verify" in waiting["available_actions"]
    assert waiting["amount_visible"] is False and waiting["financial_preview"] is None
    _money_free(waiting["entries"][0]["activity_snapshot"])
    assert api.get(f"/worklogs/{log['id']}/estimate", "supervisor1") == {
        "lines": [], "totals": [], "exceptions": [], "amount_hidden": True}
    queued = next(row for row in api.get("/worklogs?queue=true", "supervisor1") if row["id"] == log["id"])
    assert queued["amount_visible"] is False and queued["finance_snapshot"] is None

    # Approved, reviewed by Regional Finance and paid through Central Finance: still no amount for the CTC In-Charge.
    log = _rest_of_approval(api, log)
    routed = route_log(api, db, v22, log, "A")
    assert routed["finance_snapshot"] and float(routed["claims"][0]["amount"]) == 250
    later = api.get(f"/worklogs/{log['id']}", "supervisor1")
    assert later["amount_visible"] is False
    assert later["finance_snapshot"] is None and later["financial_preview"] is None
    assert later["claims"] and all(claim["amount"] is None and claim["currency"] is None for claim in later["claims"])
    listed = next(row for row in api.get("/worklogs", "supervisor1") if row["id"] == log["id"])
    assert listed["finance_snapshot"] is None
    assert later["versions"], "a saved version once the CTC In-Charge verified"
    for saved in later["versions"]:
        for entry in api.get(f"/worklogs/{log['id']}/versions/{saved['version']}", "supervisor1")["snapshot"]["entries"]:
            _money_free(entry["activity_snapshot"])

    # The provider, the technical officer and Finance still see it.
    for user in ("chw1", "tofficer1", v22["finance"]):
        seen = api.get(f"/worklogs/{log['id']}", user)
        assert seen["amount_visible"] is True and float(seen["financial_preview"]["total"]) == 250
        assert seen["entries"][0]["activity_snapshot"]["rate_value"]


def _rest_of_approval(api, log):
    body = {"review_confirmed": True, "review_type": "SERVICES"}
    api.post(f"/worklogs/{log['id']}/actions/verify", "supervisor1", body)
    api.post(f"/worklogs/{log['id']}/actions/endorse", "tofficer1", body)
    return api.post(f"/worklogs/{log['id']}/actions/authorize", "rpm1", body)


def test_someone_who_is_also_a_technical_officer_keeps_seeing_amounts():
    from types import SimpleNamespace

    from backend.core.amount_access import sees_amounts
    user = lambda *roles: SimpleNamespace(roles=list(roles), staff_id=None, unrestricted=False)  # noqa: E731
    assert sees_amounts(user("SUPERVISOR")) is False
    assert sees_amounts(user("SUPERVISOR", "FACILITY_IN_CHARGE", "PROVIDER")) is False
    assert sees_amounts(user("SUPERVISOR", "TECHNICAL_OFFICER")) is True
    assert sees_amounts(user("REGIONAL_FINANCE")) is True
    own = SimpleNamespace(staff_id=7)
    assert sees_amounts(SimpleNamespace(roles=["SUPERVISOR", "PROVIDER"], staff_id=7, unrestricted=False), own) is True
