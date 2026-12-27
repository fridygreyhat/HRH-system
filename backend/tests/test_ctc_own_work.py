"""A CTC In-Charge who also provides services records their own timesheet under a Technical permission.

hcp1 works at supervisor1's facility; these tests make hcp1 a CTC In-Charge of that facility too.
"""
import pytest


@pytest.fixture
def v2(monkeypatch):
    from backend.core import workflow_policy
    monkeypatch.setattr(workflow_policy, "NEW_RECORD_WORKFLOW_VERSION", 2)


@pytest.fixture
def hcp1_in_charge(db):
    """hcp1 also becomes the CTC In-Charge of the facility they work at, for this test only."""
    from backend.core.roles import SUPERVISOR
    from backend.models import CtcOwnWorkPermission, Role, Staff, StaffAssignment, User, UserRole, UserScope, utcnow
    user = db.query(User).filter_by(username="hcp1").one()
    staff = db.query(Staff).filter_by(user_id=user.id).one()
    facility = db.query(StaffAssignment).filter_by(staff_id=staff.id).first().facility_id
    role = UserRole(user_id=user.id, role_id=db.query(Role).filter_by(name=SUPERVISOR).one().id)
    scope = UserScope(user_id=user.id, facility_id=facility)
    db.add_all([role, scope])
    db.commit()
    yield staff
    db.query(CtcOwnWorkPermission).filter(CtcOwnWorkPermission.staff_id == staff.id,
                                          CtcOwnWorkPermission.revoked_at.is_(None)).update({"revoked_at": utcnow()})
    db.delete(scope)
    db.delete(role)
    db.commit()


def services_log(api, db, period, provider="hcp1", work_type="SERVICES"):
    """A filled-in, attested timesheet for one day, not yet submitted."""
    from backend.models import Staff, StaffAssignment, User
    staff = db.query(Staff).join(User, User.id == Staff.user_id).filter(User.username == provider).one()
    assignment = db.query(StaffAssignment).filter_by(staff_id=staff.id).first()
    log = api.post("/worklogs", provider, {"period_id": period["id"], "work_type": work_type})
    if work_type == "SERVICES":
        activity = api.post("/rates", "admin", {
            "label_en": "Synthetic in-charge service", "label_sw": "Huduma ya majaribio",
            "cadre_id": staff.cadre_id, "region_id": assignment.region_id, "item_type": "SERVICES", "form_mode": "SINGLE",
            "rate_value": 100, "currency": "TZS", "unit_type": "PER_DAY", "effective_start_date": period["start_date"],
        })
    else:
        activity = next(item for item in log["cadre"]["activities"] if item["key"] != "daily_attendance")
    fields = activity.get("field_definitions", [])
    api.put(f"/worklogs/{log['id']}/entries/{period['start_date']}", provider, {
        "activity_key": activity["key"], "hours_worked": 2, "start_time": "08:00", "end_time": "10:00",
        "measures": {key: (True if next((f.get("field_type") for f in fields if f["key"] == key), None) == "BOOLEAN" else 3)
                     for key in activity["required_fields"]},
    })
    return log


def grant(api, staff_id, user="tofficer1"):
    return api.post("/ctc-own-work", user, {"staff_id": staff_id, "reason": "Also provides CTC services at the facility"})


def test_in_charge_needs_technical_permission_to_record_own_work(api, db, period, v2, hcp1_in_charge):
    refused = api.post("/worklogs", "hcp1", {"period_id": period["id"], "work_type": "SERVICES"}, expect=403)
    assert "Technical Officer" in refused["detail"] and "CTC In-Charge" in refused["detail"]
    listed = {row["staff_id"]: row for row in api.get("/ctc-own-work", "tofficer1")}
    assert listed[hcp1_in_charge.id]["permission"] is None
    assert listed[hcp1_in_charge.id]["cadre"]
    # Only in-charges are listed and may be given permission; ordinary providers are verified by their CTC In-Charge.
    from backend.models import Staff, User
    chw1 = db.query(Staff).join(User, User.id == Staff.user_id).filter(User.username == "chw1").one()
    assert chw1.id not in listed
    api.post("/ctc-own-work", "tofficer1", {"staff_id": chw1.id, "reason": "Not an in-charge"}, expect=403)
    # Only Technical gives this permission.
    api.post("/ctc-own-work", "supervisor1", {"staff_id": hcp1_in_charge.id, "reason": "Not my decision"}, expect=403)
    api.post("/ctc-own-work", "rpm1", {"staff_id": hcp1_in_charge.id, "reason": "Not my decision"}, expect=403)

    permission = grant(api, hcp1_in_charge.id)
    assert permission["status"] == "ACTIVE" and permission["granted_by_name"] == "Technical Officer Iringa"
    grant_again = api.post("/ctc-own-work", "tofficer1", {"staff_id": hcp1_in_charge.id, "reason": "Twice"}, expect=409)
    assert "already" in grant_again["detail"]
    listed = {row["staff_id"]: row for row in api.get("/ctc-own-work", "tofficer1")}
    assert listed[hcp1_in_charge.id]["permission"]["id"] == permission["id"]


@pytest.mark.parametrize("work_type", ["SERVICES", "PAYROLL"])
def test_own_timesheet_skips_ctc_and_technical_approves(api, db, period, v2, hcp1_in_charge, work_type):
    grant(api, hcp1_in_charge.id)
    log = services_log(api, db, period, work_type=work_type)
    log = api.post(f"/worklogs/{log['id']}/actions/submit", "hcp1", {"attest": True})
    assert log["status"] == "PENDING_TECHNICAL_REVIEW"
    detail = api.get(f"/worklogs/{log['id']}", "tofficer1")
    assert detail["ctc_own_work"]["granted_by_name"] == "Technical Officer Iringa"
    assert detail["versions"] and detail["versions"][-1]["version"] == detail["version"]
    submit = [row for row in detail["audit"] if row["action"] == "submit"] if detail["audit"] else []
    assert all(row["new_status"] == "PENDING_TECHNICAL_REVIEW" for row in submit)
    # The other CTC In-Charge of the facility has nothing to verify, and nobody can send it back to the CTC step.
    assert log["id"] not in {row["id"] for row in api.get("/worklogs?queue=true", "supervisor1")}
    api.post(f"/worklogs/{log['id']}/actions/verify", "supervisor1",
             {"review_confirmed": True, "review_type": work_type}, expect=403)
    assert "return_to_reviewer" not in detail["available_actions"]
    refused = api.post(f"/worklogs/{log['id']}/actions/return_to_reviewer", "tofficer1",
                       {"review_confirmed": True, "review_type": work_type, "comment": "Back to CTC"}, expect=403)
    assert "own timesheet" in refused["detail"]
    # Technical approves; RM and Regional Finance follow as for everyone.
    assert log["id"] in {row["id"] for row in api.get(f"/worklogs?queue=true&work_type={work_type}", "tofficer1")}
    assert "endorse" in detail["available_actions"]
    log = api.post(f"/worklogs/{log['id']}/actions/endorse", "tofficer1", {"review_confirmed": True, "review_type": work_type})
    assert log["status"] == "PENDING_RPM_AUTHORIZATION"
    log = api.post(f"/worklogs/{log['id']}/actions/authorize", "rpm1", {"review_confirmed": True, "review_type": work_type})
    assert log["status"] == ("PENDING_FINANCE_REVIEW" if work_type == "SERVICES" else "APPROVED")


def test_revoked_permission_stops_the_next_submission(api, db, period, v2, hcp1_in_charge):
    permission = grant(api, hcp1_in_charge.id)
    log = services_log(api, db, period)
    log = api.post(f"/worklogs/{log['id']}/actions/submit", "hcp1", {"attest": True})
    api.post(f"/worklogs/{log['id']}/actions/return", "tofficer1",
             {"review_confirmed": True, "review_type": "SERVICES", "comment": "Correct the hours"})
    revoked = api.call("DELETE", f"/ctc-own-work/{permission['id']}", "tofficer1")
    assert revoked["status"] == "REVOKED" and revoked["revoked_by_name"] == "Technical Officer Iringa"
    refused = api.post(f"/worklogs/{log['id']}/actions/submit", "hcp1", {"attest": True}, expect=403)
    assert "Technical Officer" in refused["detail"]
    # A new permission lets the corrected timesheet go to Technical again.
    grant(api, hcp1_in_charge.id)
    assert api.post(f"/worklogs/{log['id']}/actions/submit", "hcp1", {"attest": True})["status"] == "PENDING_TECHNICAL_REVIEW"


def test_permission_follows_technical_cadre_scope(api, db, hcp1_in_charge):
    """A Technical Officer whose technical area has no HCP cadre neither sees nor grants for an HCP in-charge."""
    from backend.core.roles import TECHNICAL_OFFICER
    from backend.models import Cadre, Facility, StaffAssignment, User, UserReviewCadre
    from backend.tests.demo_data import DEMO_PASSWORD, _user
    facility = db.get(Facility, db.query(StaffAssignment).filter_by(staff_id=hcp1_in_charge.id).first().facility_id)
    officer = _user(db, "tofficer_chw_only", "Technical Officer CHW only", "+255710000299", [TECHNICAL_OFFICER],
                    DEMO_PASSWORD, [{"cluster_id": facility.cluster_id}])
    db.flush()
    chw = db.query(Cadre).filter_by(code="CHW").one()
    if not db.query(UserReviewCadre).filter_by(user_id=officer.id).count():
        db.add(UserReviewCadre(user_id=officer.id, cadre_id=chw.id))
    db.commit()
    assert hcp1_in_charge.id not in {row["staff_id"] for row in api.get("/ctc-own-work", "tofficer_chw_only")}
    api.post("/ctc-own-work", "tofficer_chw_only", {"staff_id": hcp1_in_charge.id, "reason": "Outside my cadre"}, expect=403)
    permission = grant(api, hcp1_in_charge.id)
    api.call("DELETE", f"/ctc-own-work/{permission['id']}", "tofficer_chw_only", expect=403)
    assert db.query(User).filter_by(username="tofficer_chw_only").one()


def test_provider_at_another_facility_keeps_the_usual_ctc_step(api, db, period, v2):
    """An ordinary provider is still verified by their facility's CTC In-Charge, permission or not."""
    log = services_log(api, db, period, provider="chw1")
    log = api.post(f"/worklogs/{log['id']}/actions/submit", "chw1", {"attest": True})
    assert log["status"] == "PENDING_CTC_VERIFICATION"
    assert api.get(f"/worklogs/{log['id']}", "chw1")["ctc_own_work"] is None
