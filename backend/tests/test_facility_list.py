"""The FHI360 facility list (backend/data/tz_facilities.csv): councils, wards and HFR codes."""
import csv

from backend.models import District, Facility, Region, Ward
from backend.seed import FACILITIES_CSV, _seed_facilities


def _place(db, hfr_code):
    return (db.query(Facility.name, Ward.name, District.name, Region.name)
            .join(Ward, Ward.id == Facility.ward_id).join(District, District.id == Ward.district_id)
            .join(Region, Region.id == District.region_id).filter(Facility.hfr_code == hfr_code).one())


def test_every_listed_facility_is_seeded_once_under_its_council(db):
    with open(FACILITIES_CSV, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len({r["hfr_code"] for r in rows})
    seeded = {code for (code,) in db.query(Facility.hfr_code).filter(Facility.hfr_code.isnot(None))}
    assert {r["hfr_code"] for r in rows} <= seeded
    assert _place(db, "109439-0") == ("Magereza Dispensary", "Olasiti", "Arusha CC", "Arusha")
    # A newer council (split from Lindi DC after 2012) holds its own wards.
    assert _place(db, rows[[r["council"] for r in rows].index("Mtama DC")]["hfr_code"])[2:] == ("Mtama DC", "Lindi")


def test_gazetteer_districts_carry_council_names(db):
    iringa = db.query(Region).filter_by(name="Iringa").one()
    names = {d.name for d in db.query(District).filter_by(region_id=iringa.id)}
    assert {"Iringa DC", "Iringa MC", "Kilolo DC", "Mafinga TC", "Mufindi DC"} <= names
    assert not names & {"Iringa", "Iringa Urban", "Mafinga Township Authority"}


def test_facilities_without_a_ward_are_under_ward_not_set(db):
    with open(FACILITIES_CSV, encoding="utf-8") as f:
        unset = [r for r in csv.DictReader(f) if r["ward"] == "Ward not set"]
    assert unset
    assert _place(db, unset[0]["hfr_code"])[1] == "Ward not set"


def test_seeding_again_changes_nothing_and_keeps_admin_edits(db):
    facility = db.query(Facility).filter_by(hfr_code="109439-0").one()
    facility.name = "Magereza Dispensary (renamed by admin)"
    db.commit()
    counts = (db.query(District).count(), db.query(Ward).count(), db.query(Facility).count())
    _seed_facilities(db)
    db.commit()
    assert (db.query(District).count(), db.query(Ward).count(), db.query(Facility).count()) == counts
    assert db.query(Facility).filter_by(hfr_code="109439-0").one().name == "Magereza Dispensary (renamed by admin)"
    facility.name = "Magereza Dispensary"
    db.commit()


def test_blank_hfr_code_is_stored_as_none(api):
    ward = api.get("/admin/wards", "central1")[0]
    first = api.post("/admin/facilities", "central1", {"name": "TEST no code one", "ward_id": ward["id"], "hfr_code": "  "})
    second = api.post("/admin/facilities", "central1", {"name": "TEST no code two", "ward_id": ward["id"], "hfr_code": ""})
    assert first["hfr_code"] is None and second["hfr_code"] is None
    api.post("/admin/facilities", "central1", {"name": "TEST duplicate code", "ward_id": ward["id"], "hfr_code": "109439-0"}, expect=409)
