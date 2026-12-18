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
    assert [c.value for c in wb["Roster"][1]][-2:] == ["account_roles", "create_account"]
    assert [row[1] for row in wb["Accepted values"].iter_rows(values_only=True) if row[0] == "create_account"] == ["YES", "NO"]
    accepted = [row[1] for row in wb["Accepted values"].iter_rows(values_only=True) if row[0] == "account_roles"]
    assert accepted == ["CTC_IN_CHARGE", "FACILITY_IN_CHARGE", "CTC_IN_CHARGE + FACILITY_IN_CHARGE"]


def test_account_roles_accept_the_names_people_write():
    import pytest
    from backend.core.roles import FACILITY_IN_CHARGE, SUPERVISOR
    from backend.services.roster_accounts import roles_from_cell
    for cell in ("CTC_IN_CHARGE", "CTC In-Charge", "ctc incharge", "CTC In‑Charge"):
        assert roles_from_cell(cell, 1) == [SUPERVISOR]
    for cell in ("CTC_IN_CHARGE + FACILITY_IN_CHARGE", "Facility In-Charge, CTC In-Charge", "CTC In-Charge and Facility in charge"):
        assert sorted(roles_from_cell(cell, 1)) == sorted([SUPERVISOR, FACILITY_IN_CHARGE])
    assert roles_from_cell("", 1) == [] and roles_from_cell(None, None) == []
    with pytest.raises(ValueError, match="Unknown account role 'Doctor'"):
        roles_from_cell("Doctor", 1)
    with pytest.raises(ValueError, match="needs the facility"):
        roles_from_cell("CTC In-Charge", None)


PICK_HEAD = ("first_name,middle_name,last_name,phone,id_type,id_number,tin_number,cadre,occupation,region,district,ward,facility,"
             "section,start_date,account_roles,create_account\n")


def _pick_row(first, last, phone, choice, nida=True, roles=""):
    number = national_id()["id_number"] if nida else ""
    return (f"{first},,{last},{phone},{'NIDA' if nida else ''},{number},,HCP,Nurse,Lindi,Lindi Urban,Mikumbi,"
            f"Police Dispensary,OPD,2026-12-01,{roles},{choice}\n")


def test_the_create_account_column_picks_who_gets_an_account(api, db):
    rows = (_pick_row("Pick", "Yes", "0780 587 041", "YES")
            + _pick_row("Pick", "No", "0780 587 042", "NO")
            + _pick_row("Pick", "Blank", "0780 587 043", "")
            + _pick_row("Pick", "Ndiyo", "0780 587 044", "Ndiyo", nida=False)
            + _pick_row("Pick", "Maybe", "0780 587 045", "maybe"))
    # Without the tick box only the rows marked YES get an account; a person without NIDA or TIN is still imported.
    result = api.call("POST", "/staff/import", "admin", files={"file": ("pick.csv", PICK_HEAD + rows, "text/csv")},
                      data={"enrollment_source": "ROSTER_IMPORT"}, expect=201)
    assert result["created_count"] == 4 and [e["line"] for e in result["errors"]] == [6]
    assert "create_account must be YES or NO" in result["errors"][0]["error"]
    assert sorted(a["username"] for a in result["accounts"]) == ["pick.ndiyo", "pick.yes"] and result["accounts_file"]
    assert db.query(Staff).filter_by(verified_phone="+255780587044").one().id_number is None
    # With the tick box, a blank row gets one too, but NO still means no account.
    again = api.call("POST", "/staff/import", "admin", files={"file": ("pick.csv", PICK_HEAD + rows, "text/csv")},
                     data={"enrollment_source": "ROSTER_IMPORT", "create_accounts": "true"}, expect=201)
    assert [a["username"] for a in again["accounts"]] == ["pick.blank"]
    assert db.query(Staff).filter_by(verified_phone="+255780587042").one().user_id is None


def test_only_a_system_administrator_creates_accounts_from_the_column(api, db):
    rows = _pick_row("Central", "Asks", "0780 587 051", "YES") + _pick_row("Central", "Plain", "0780 587 052", "")
    result = api.call("POST", "/staff/import", "central1", files={"file": ("pick.csv", PICK_HEAD + rows, "text/csv")},
                      data={"enrollment_source": "ROSTER_IMPORT"}, expect=201)
    assert result["created_count"] == 1 and "Only a system administrator" in result["errors"][0]["error"]
    assert "accounts" not in result


BANK_HEAD = ("first_name,middle_name,last_name,phone,cadre,occupation,region,district,ward,facility,section,start_date,"
             "bank_name,bank_account,username,create_account\n")


def _bank_row(first, last, phone, bank="", account="", username=""):
    return (f"{first},,{last},{phone},HCP,Nurse,Lindi,Lindi Urban,Mikumbi,Police Dispensary,OPD,2026-12-01,"
            f"{bank},{account},{username},YES\n")


def _bank_import(api, rows):
    return api.call("POST", "/staff/import", "admin", files={"file": ("bank.csv", BANK_HEAD + rows, "text/csv")},
                    data={"enrollment_source": "ROSTER_IMPORT"}, expect=201)


def test_the_roster_brings_bank_details_and_a_chosen_username(api, db):
    rows = (_bank_row("Bank", "Saved", "0780 587 061", "CRDB Bank", "0152 2789-44000", "BSaved")
            + _bank_row("Bank", "None", "0780 587 062")
            + _bank_row("Bank", "Half", "0780 587 063", "NMB", "")
            + _bank_row("Bank", "Short", "0780 587 064", "NMB", "123")
            + _bank_row("Bank", "Taken", "0780 587 065", "NMB", "40100200365", "bsaved")
            + _bank_row("Bank", "Badname", "0780 587 066", "NMB", "40100200366", "b saved!"))
    result = _bank_import(api, rows)
    errors = {e["line"]: e["error"] for e in result["errors"]}
    assert result["created_count"] == 2 and sorted(errors) == [4, 5, 6, 7], errors
    assert "together" in errors[4] and "6 to 34 digits" in errors[5]
    assert "already taken" in errors[6] and "use 3 to 60" in errors[7]
    saved = db.query(Staff).filter_by(verified_phone="+255780587061").one()
    assert (saved.bank_name, saved.bank_account_number) == ("CRDB Bank", "015227894400" + "0")
    none = db.query(Staff).filter_by(verified_phone="+255780587062").one()
    assert (none.bank_name, none.bank_account_number) == (None, None)
    usernames = {a["name"]: a["username"] for a in result["accounts"]}
    assert usernames == {"Bank Saved": "bsaved", "Bank None": "bank.none"}
    from backend.services import provider_payment_details as pd
    assert pd.details(saved)["bank_account_number"] == "0152278944000"
    # The audit never keeps the full account number.
    from backend.models import AuditEvent
    assert "0152278944000" not in str([e.after for e in db.query(AuditEvent).filter_by(entity_type="staff", entity_id=str(saved.id))])

    # Uploading again fills in bank details for someone who had none, but never overwrites ones on file.
    again = _bank_import(api, _bank_row("Bank", "None", "0780 587 062", "NMB", "40100200362")
                         + _bank_row("Bank", "Saved", "0780 587 061", "NMB", "40100200361"))
    assert [e["line"] for e in again["errors"]] == [3] and "different bank details" in again["errors"][0]["error"]
    db.expire_all()
    assert db.query(Staff).filter_by(verified_phone="+255780587062").one().bank_account_number == "40100200362"
    assert db.query(Staff).filter_by(verified_phone="+255780587061").one().bank_name == "CRDB Bank"
    assert not again.get("accounts")  # both already have accounts
