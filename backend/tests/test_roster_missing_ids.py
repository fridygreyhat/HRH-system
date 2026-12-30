"""A roster row with no TIN, no National ID (NIDA) or Voter ID, or other optional cells empty is still imported,
with its sign-in account; the numbers can be added later on the staff record."""
from backend.models import Staff, User

from .conftest import national_id

HEAD = "first_name,middle_name,last_name,phone,id_type,id_number,tin_number,cadre,occupation,region,district,ward,facility,section,start_date,account_roles\n"


def _import(api, rows):
    return api.call("POST", "/staff/import", "admin", files={"file": ("roster.csv", HEAD + rows, "text/csv")},
                    data={"enrollment_source": "ROSTER_IMPORT", "create_accounts": "true"}, expect=201)


def _person(db, phone):
    db.expire_all()
    return db.query(Staff).filter(Staff.verified_phone == phone).one()


def test_people_with_no_tin_nida_or_voter_id_are_imported_with_accounts(api, db):
    result = _import(api, (
        "Asha,,Mussa,0788 410 001,,,,CHW,,Lindi,,,,,2026-12-01,\n"                                   # every optional cell empty
        "Baraka,,Juma,0788 410 002,,,,HCP,Nurse,Lindi,Lindi MC,Mikumbi,Police Dispensary,OPD,2026-12-01,\n"  # no TIN, no ID
        f"Chausiku,,Ali,0788 410 003,NIDA,{national_id()['id_number']},,HCP,Nurse,Lindi,Lindi MC,Mikumbi,Police Dispensary,OPD,2026-12-01,\n"  # ID, no TIN
    ))
    assert (result["created_count"], result["error_count"]) == (3, 0), result["errors"]
    assert len(result["accounts"]) == 3
    for phone in ("+255788410001", "+255788410002"):
        person = _person(db, phone)
        assert (person.tin_number, person.id_type, person.id_number) == (None, None, None)
        assert person.user_id and db.get(User, person.user_id).is_active


def test_an_id_type_with_no_number_is_taken_as_no_id(api, db):
    result = _import(api, "Dotto,,Hamisi,0788 410 004,NIDA,,,CHW,,Lindi,,,,,2026-12-01,\n"
                          "Eliya,,Kweka,0788 410 005,VOTER,,,CHW,,Lindi,,,,,2026-12-01,\n")
    assert (result["created_count"], result["error_count"]) == (2, 0), result["errors"]
    assert (_person(db, "+255788410004").id_type, _person(db, "+255788410004").id_number) == (None, None)


def test_a_national_id_number_with_no_type_is_read_as_nida(api, db):
    number = national_id()["id_number"]
    result = _import(api, f"Fatuma,,Said,0788 410 006,,{number},,CHW,,Lindi,,,,,2026-12-01,\n")
    assert (result["created_count"], result["error_count"]) == (1, 0), result["errors"]
    assert _person(db, "+255788410006").id_type == "NIDA"


def test_a_voter_number_with_no_type_is_read_as_voter_and_an_unclear_number_is_reported(api, db):
    result = _import(api, "Gideon,,Mrema,0788 410 007,,T-1234-5678-9,,CHW,,Lindi,,,,,2026-12-01,\n"
                          "Halima,,Omari,0788 410 008,,12345,,CHW,,Lindi,,,,,2026-12-01,\n")
    assert (result["created_count"], result["error_count"]) == (1, 1), result["errors"]
    assert _person(db, "+255788410007").id_type == "VOTER"
    assert result["errors"][0]["line"] == 3 and "leave both cells blank" in result["errors"][0]["error"]
