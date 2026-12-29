"""The PRF dashboard: Central Finance, Regional Finance and Oversight see recorded PRFs, their payment and proof."""
import uuid

import pytest
from openpyxl import load_workbook
from io import BytesIO

from backend.core.timeutil import local_today
from backend.models import AuditEvent, PaymentClaim
from .test_approval_route_access import route  # noqa: F401
from .test_payment_requests import claims, download, pay, prf  # noqa: F401
from .conftest import PASSWORD
from .test_v22_finance import v22  # noqa: F401


@pytest.fixture(autouse=True)
def forget_test_prfs(db):
    """These PRFs would otherwise stay in the shared test database for the other PRF tests."""
    yield
    from backend.models import PaymentRequestForm, PaymentRequestFormClaim
    db.rollback()
    ids = [i for (i,) in db.query(PaymentRequestForm.id).filter(PaymentRequestForm.prf_number.like("PRF_DASH_%"))]
    if ids:
        db.query(PaymentRequestFormClaim).filter(PaymentRequestFormClaim.prf_id.in_(ids)).delete(synchronize_session=False)
        db.query(PaymentRequestForm).filter(PaymentRequestForm.id.in_(ids)).delete(synchronize_session=False)
        db.commit()


@pytest.fixture
def oversight(db):
    from backend.core.roles import OVERSIGHT
    from backend.core.security import hash_password
    from backend.models import Role, User, UserRole
    user = User(username="oversight_" + uuid.uuid4().hex[:8], full_name="Test Oversight", hashed_password=hash_password(PASSWORD),
                phone="+2557" + str(uuid.uuid4().int % 100000000).zfill(8), must_change_password=False)
    db.add(user)
    db.flush()
    db.add(UserRole(user_id=user.id, role_id=db.query(Role).filter(Role.name == OVERSIGHT).one().id))
    db.commit()
    return user.username


def dashboard(api, user, month, expect=200, **params):
    query = "&".join(f"{key}={value}" for key, value in params.items())
    response = api.client.get(f"/finance/prf-dashboard?start={month}&end={month}{'&' + query if query else ''}",
                              headers={"Authorization": f"Bearer {api.token(user)}"})
    assert response.status_code == expect, response.text
    return response.json()


def row_for(data, prf_id):
    return next(row for row in data["prfs"] if row["id"] == prf_id)


def test_the_dashboard_shows_a_prf_waiting_for_proof_then_paid_with_its_proof(api, db, claims, oversight):  # noqa: F811
    first, month = claims("chw1", 300)
    second, _ = claims("hcp1", 450)
    recorded = prf(api, int(download(api, month).headers["x-download-id"]), "PRF-DASH-1")

    data = dashboard(api, "fhifin1", month)
    row = row_for(data, recorded["id"])
    assert row["status"] == "AWAITING_PROOF" and row["requested"] == {"TZS": "750.00"} and row["paid"] == {"TZS": "0.00"}
    assert row["proof"] is None and data["kpis"]["awaiting_proof"] >= 1
    assert recorded["id"] in {r["id"] for r in dashboard(api, "fhifin1", month, status="AWAITING_PROOF")["prfs"]}
    assert recorded["id"] not in {r["id"] for r in dashboard(api, "fhifin1", month, status="PAID")["prfs"]}

    pay(api, recorded["id"], payment_method="BANK")
    data = dashboard(api, oversight, month)
    row = row_for(data, recorded["id"])
    assert row["status"] == "PAID" and row["paid"] == {"TZS": "750.00"} and row["paid_count"] == 2
    assert row["proof"]["payment_reference"] == "BANK-REF-1" and row["proof"]["file_name"] == "schedule.png"
    assert row["days_to_pay"] == 0
    month_row = next(m for m in data["by_month"] if m["month"] == month)
    assert month_row["prfs"] >= 1

    detail = api.get(f"/finance/prf-dashboard/{recorded['id']}", oversight)
    assert {r["claim_id"] for r in detail["rows"]} == {first.id, second.id}
    assert {r["payment_status"] for r in detail["rows"]} == {"PAID"}
    proof = api.client.get(f"/finance/prf-dashboard/{recorded['id']}/proof", headers={"Authorization": f"Bearer {api.token(oversight)}"})
    assert proof.status_code == 200 and proof.content.startswith(b"\x89PNG")
    assert db.query(AuditEvent).filter_by(action="download", entity_type="payment_proof").count() >= 1


def test_regional_finance_sees_only_the_claims_in_their_scope(api, db, claims, v22):  # noqa: F811
    first, month = claims("chw1", 300)
    second, _ = claims("hcp1", 450)
    recorded = prf(api, int(download(api, month).headers["x-download-id"]), "PRF-DASH-2")
    row = row_for(dashboard(api, v22["finance"], month), recorded["id"])
    ids = {r["claim_id"] for r in api.get(f"/finance/prf-dashboard/{recorded['id']}", v22["finance"])["rows"]}
    assert first.id in ids and row["claim_count"] == len(ids) <= 2
    # Regional Finance reads the dashboard but cannot upload proof or download the payment list.
    pay(api, recorded["id"], user=v22["finance"], expect=403)
    listed = api.client.get(f"/finance/prf-dashboard/{recorded['id']}/list", headers={"Authorization": f"Bearer {api.token(v22['finance'])}"})
    assert listed.status_code == 403


def test_central_finance_downloads_exactly_the_list_on_the_prf(api, db, claims):  # noqa: F811
    first, month = claims("chw1", 300)
    second, _ = claims("hcp1", 450)
    recorded = prf(api, int(download(api, month).headers["x-download-id"]), "PRF/DASH/3")
    later, _ = claims("clerk1", 200)  # arrives after the PRF: not on its list
    response = api.client.get(f"/finance/prf-dashboard/{recorded['id']}/list", headers={"Authorization": f"Bearer {api.token('fhifin1')}"})
    assert response.status_code == 200 and "prf-PRF-DASH-3-payment-list.xlsx" in response.headers["content-disposition"]
    book = load_workbook(BytesIO(response.content))
    text = " ".join(str(cell) for sheet in book.worksheets for row in sheet.iter_rows(values_only=True) for cell in row if cell is not None)
    assert "PRF PRF/DASH/3" in text and " 300 " in text.replace(",", "") and " 450 " in text.replace(",", "")
    assert "Data Clerk" not in text  # the clerk's claim came after the PRF
    pdf = api.client.get(f"/finance/prf-dashboard/{recorded['id']}/list?format=pdf", headers={"Authorization": f"Bearer {api.token('fhifin1')}"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert db.query(AuditEvent).filter_by(action="download_list", entity_id=str(recorded["id"])).count() == 2


def test_people_outside_finance_cannot_read_the_dashboard(api):
    month = local_today().strftime("%Y-%m")
    dashboard(api, "chw1", month, expect=403)
    assert api.client.get("/finance/prf-dashboard/1", headers={"Authorization": f"Bearer {api.token('chw1')}"}).status_code == 403
    response = api.client.get(f"/finance/prf-dashboard?start={month}&end=2000-01", headers={"Authorization": f"Bearer {api.token('fhifin1')}"})
    assert response.status_code == 422


def test_an_unknown_prf_is_not_found(api):
    response = api.client.get("/finance/prf-dashboard/999999", headers={"Authorization": f"Bearer {api.token('fhifin1')}"})
    assert response.status_code == 404



def test_the_administrator_sees_every_paid_dashboard(api, claims):  # noqa: F811
    _, month = claims("chw1", 300)
    recorded = prf(api, int(download(api, month).headers["x-download-id"]), "PRF-ADMIN-1")
    assert recorded["id"] in {r["id"] for r in dashboard(api, "admin", month)["prfs"]}
    api.get(f"/finance/prf-dashboard/{recorded['id']}", "admin")
    api.get("/monthly-service-budgets", "admin")
    api.get(f"/finance/reconciliation/overview?start={month}&end={month}", "admin")
