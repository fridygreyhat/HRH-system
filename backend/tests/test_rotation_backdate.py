"""Someone registered after they started work (placed from the 10th, working since the 26th of the month before):
Rotate with the earlier date moves their one placement back, so that earlier month's timesheet can be made."""
from datetime import date
from itertools import count
from types import SimpleNamespace

from backend.models import AuditEvent, Facility, PayPeriod, Region, Staff, StaffAssignment, WorkLog
from backend.services.scope import assignment_for_period

phones = count(700820001)


def demo_facility_id():
    from backend.db.session import SessionLocal
    with SessionLocal() as db:
        return db.query(Facility.id).filter_by(name="DEMO Iringa Dispensary").scalar()


NOVEMBER = SimpleNamespace(start_date=date(2026, 10, 26), end_date=date(2026, 11, 25), region_id=None)


def registered_late(api, db, start="2026-12-10"):
    region = db.query(Region).filter(Region.name == "Iringa").one()
    staff = api.post("/staff", "central1", {
        "cadre_id": 3, "first_name": "Late", "last_name": "Registration", "verified_phone": f"+255{next(phones)}",
        "occupation": "Nurse", "employment_start_date": start,
        "assignment": {"region_id": region.id, "facility_id": demo_facility_id(), "section": "OPD"}}, expect=201)
    return staff, region


def rotate(api, staff, region, effective, section="OPD", expect=None):
    return api.call("POST", f"/staff/{staff['id']}/rotate", "central1", {
        "effective_date": effective, "reason": "Worked since 26 October",
        "assignment": {"region_id": region.id, "facility_id": demo_facility_id(), "section": section}}, expect=expect)


def test_an_earlier_date_moves_the_only_placement_back_so_the_earlier_month_works(api, db):
    staff, region = registered_late(api, db)
    assert assignment_for_period(db, staff["id"], NOVEMBER) is None  # registered on 10 Dec: no November placement
    rotate(api, staff, region, "2026-10-26", section="CTC")
    db.expire_all()
    rows = db.query(StaffAssignment).filter_by(staff_id=staff["id"]).all()
    assert [(row.start_date, row.end_date, row.section) for row in rows] == [(date(2026, 10, 26), None, "CTC")]
    assert db.get(Staff, staff["id"]).employment_start_date == date(2026, 10, 26)
    assert assignment_for_period(db, staff["id"], NOVEMBER).id == rows[0].id
    event = db.query(AuditEvent).filter_by(entity_type="staff_assignment", entity_id=str(rows[0].id), action="move_placement_back").one()
    assert event.before["start_date"] == "2026-12-10" and event.after["start_date"] == "2026-10-26"


def test_submitted_work_keeps_its_placement_dates(api, db):
    staff, region = registered_late(api, db)
    row = db.query(StaffAssignment).filter_by(staff_id=staff["id"]).one()
    db.add(WorkLog(staff_id=staff["id"], period_id=db.query(PayPeriod.id).first()[0], assignment_id=row.id, cadre_id=3,
                   status="PENDING_TECHNICAL_REVIEW"))
    db.commit()
    rotate(api, staff, region, "2026-10-26", expect=409)
    db.expire_all()
    assert db.get(StaffAssignment, row.id).start_date == date(2026, 12, 10)


def test_a_started_draft_moves_back_only_with_the_same_placement(api, db):
    staff, region = registered_late(api, db)
    row = db.query(StaffAssignment).filter_by(staff_id=staff["id"]).one()
    db.add(WorkLog(staff_id=staff["id"], period_id=db.query(PayPeriod.id).first()[0], assignment_id=row.id, cadre_id=3, status="DRAFT"))
    db.commit()
    rotate(api, staff, region, "2026-10-26", section="CTC", expect=409)  # would change the draft's place
    rotate(api, staff, region, "2026-10-26")  # same place, earlier start
    db.expire_all()
    assert db.get(StaffAssignment, row.id).start_date == date(2026, 10, 26)


def test_a_second_placement_cannot_move_before_the_first(api, db):
    staff, region = registered_late(api, db, start="2026-09-01")
    rotate(api, staff, region, "2026-12-10", section="CTC")  # an ordinary rotation
    rotate(api, staff, region, "2026-11-01", expect=422)
    db.expire_all()
    starts = sorted(row.start_date for row in db.query(StaffAssignment).filter_by(staff_id=staff["id"]))
    assert starts == [date(2026, 9, 1), date(2026, 12, 10)]
