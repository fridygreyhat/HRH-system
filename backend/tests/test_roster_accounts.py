"""A roster import can also create each new person's sign-in account, and make a facility's in-charge an approver."""
import base64
import io

from openpyxl import load_workbook

from backend.models import RosterImport, Staff, User, UserRole, UserScope

from .conftest import national_id

HEAD = ("first_name,middle_name,last_name,phone,id_type,id_number,cadre,occupation,region,district,ward,facility,section,"
        "start_date,account_roles\n")


def _row(first, last, phone, roles="", cadre="HCP", occupation="Nurse"):
    return (f"{first},,{last},{phone},NIDA,{national_id()['id_number']},{cadre},{occupation},Lindi,Lindi Urban,Mikumbi,"
            f"Police Dispensary,OPD,2026-12-01,{roles}\n")


def _import(api, user, rows, create=True, expect=201):
    data = {"enrollment_source": "ROSTER_IMPORT", **({"create_accounts": "true"} if create else {})}
    return api.call("POST", "/staff/import", user, files={"file": ("lindi.csv", HEAD + rows, "text/csv")}, data=data, expect=expect)


def _roles(db, user_id):
    from backend.models import Role
    return sorted(name for (name,) in db.query(Role.name).join(UserRole, UserRole.role_id == Role.id).filter(UserRole.user_id == user_id))


def test_import_creates_accounts_and_in_charge_roles(api, db):
    rows = (_row("Selemani", "Mwambe", "0780 587 001")
            + _row("Anthony", "Mnyambuge", "0780 587 002", "CTC_IN_CHARGE + FACILITY_IN_CHARGE", occupation="Clinical Officer")
            + _row("Judith", "Mchome", "0780 587 003", "CTC_IN_CHARGE")
            + _row("Selemani", "Mwambe", "0780 587 004"))  # same name, another person
    result = _import(api, "admin", rows)
    assert (result["created_count"], result["error_count"]) == (4, 0), result["errors"]
    accounts = {a["line"]: a for a in result["accounts"]}
    assert [accounts[line]["username"] for line in (2, 3, 4, 5)] == ["selemani.mwambe", "anthony.mnyambuge", "judith.mchome", "selemani.mwambe2"]
    assert accounts[3]["roles"] == ["Provider", "CTC In-Charge", "Facility In-Charge"]
    assert accounts[2]["roles"] == ["Provider"]

    anthony = db.query(User).filter_by(username="anthony.mnyambuge").one()
    staff = db.query(Staff).filter_by(user_id=anthony.id).one()
    assert anthony.must_change_password is True and anthony.phone == staff.verified_phone
    assert _roles(db, anthony.id) == ["FACILITY_IN_CHARGE", "PROVIDER", "SUPERVISOR"]
    facility_id = db.query(UserScope.facility_id).filter_by(user_id=anthony.id).scalar()
    from backend.models import StaffAssignment
    assert facility_id and facility_id == db.query(StaffAssignment.facility_id).filter_by(staff_id=staff.id).scalar()
    selemani = db.query(User).filter_by(username="selemani.mwambe").one()
    assert _roles(db, selemani.id) == ["PROVIDER"] and not db.query(UserScope).filter_by(user_id=selemani.id).count()

    # The temporary password works once, then has to be changed.
    login = api.client.post("/auth/login", data={"username": "judith.mchome", "password": accounts[4]["temporary_password"]})
    assert login.status_code == 200, login.text

    # Never stored: not on the import record, and the workbook in the response carries them.
    saved = db.get(RosterImport, result["id"])
    assert accounts[4]["temporary_password"] not in str(saved.errors) and not hasattr(saved, "accounts_file")
    sheet = load_workbook(io.BytesIO(base64.b64decode(result["accounts_file"])))["Accounts"]
    table = [row for row in sheet.iter_rows(min_row=5, values_only=True) if row[0]]
    assert [(row[3], row[4]) for row in table] == [(a["username"], a["temporary_password"]) for a in result["accounts"]]

    # Importing the same people again makes no second account.
    again = _import(api, "admin", rows)
    assert again["accounts"] == [] and again["accounts_file"] is None


def test_bad_account_rows_are_reported_and_the_rest_imported(api, db):
    db.add(User(username="already.here", hashed_password="x", full_name="Someone", phone="+255780587013"))
    db.commit()
    rows = (_row("Good", "Person", "0780 587 011")
            + _row("Bad", "Role", "0780 587 012", "DOCTOR")
            + _row("Phone", "Taken", "0780 587 013")
            + "No,,Facility,0780 587 014,NIDA," + national_id()["id_number"] + ",HCP,Nurse,Lindi,,,,,2026-12-01,CTC_IN_CHARGE\n")
    result = _import(api, "admin", rows)
    errors = {e["line"]: e["error"] for e in result["errors"]}
    assert result["created_count"] == 1 and [a["username"] for a in result["accounts"]] == ["good.person"]
    assert "Unknown account role 'DOCTOR'" in errors[3]
    assert "already belongs to the account 'already.here'" in errors[4]
    assert "needs the facility" in errors[5]
    # A refused row leaves nothing behind: no half-made staff record without its account.
    assert not db.query(Staff).filter(Staff.first_name.in_(["Bad", "Phone", "No"])).count()


def test_only_a_system_administrator_creates_accounts(api, db):
    _import(api, "central1", _row("Central", "Admin", "0780 587 021"), expect=403)
    plain = _import(api, "central1", _row("Central", "Admin", "0780 587 021"), create=False)
    assert plain["created_count"] == 1 and "accounts" not in plain
    # Without the option the account_roles column is simply not used.
    assert not db.query(User).filter(User.phone == "+255780587021").count()


def test_the_template_offers_the_account_roles_column(api):
    raw = api.client.get("/staff/import-template.xlsx", headers={"Authorization": f"Bearer {api.token('admin')}"}).content
    wb = load_workbook(io.BytesIO(raw))
    assert [c.value for c in wb["Roster"][1]][-1] == "account_roles"
    accepted = [row[1] for row in wb["Accepted values"].iter_rows(values_only=True) if row[0] == "account_roles"]
    assert accepted == ["CTC_IN_CHARGE", "FACILITY_IN_CHARGE", "CTC_IN_CHARGE + FACILITY_IN_CHARGE"]
