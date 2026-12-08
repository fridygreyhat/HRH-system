"""Community TB activities (Shughuli za TB za jamii): a Services day for CHWs placed in a community area only."""
from contextlib import contextmanager
from datetime import date, timedelta

from backend.models import Staff, StaffAssignment, User
from backend.services.chw_forms import CHW_COMMUNITY_TB_FIELDS, COMMUNITY_TB_KEY
from backend.tests.test_chw_timesheet import new_workflow  # noqa: F401  (fixture)

KEYS = [field[0] for field in CHW_COMMUNITY_TB_FIELDS]


@contextmanager
def placed_in_community(db, username="chw1"):
    """Move the CHW's placement off the facility for one test, then put it back."""
    placement = (db.query(StaffAssignment).join(Staff, Staff.id == StaffAssignment.staff_id)
                 .join(User, User.id == Staff.user_id).filter(User.username == username).first())
    facility = placement.facility_id
    placement.facility_id = None
    db.commit()
    try:
        yield placement
    finally:
        db.rollback()
        placement.facility_id = facility
        db.commit()


def a_weekday(period):
    day = date.fromisoformat(period["start_date"])
    return day + timedelta(days=1) if day.weekday() == 6 else day


def offered(api, log_id, user="chw1"):
    return {item["key"]: item for item in api.get(f"/worklogs/{log_id}", user)["cadre"]["activities"]}


def test_facility_chws_are_not_offered_community_tb(api, period, new_workflow):
    log = api.post("/worklogs", "chw1", {"period_id": period["id"], "work_type": "SERVICES"})
    assert COMMUNITY_TB_KEY not in offered(api, log["id"])
    assert "chw_tb_contact_tracing" in offered(api, log["id"])  # kept beside it
    payload = {"activity_key": COMMUNITY_TB_KEY, "hours_worked": 4, "measures": dict.fromkeys(KEYS, 1)}
    api.put(f"/worklogs/{log['id']}/entries/{a_weekday(period)}", "chw1", payload, expect=422)


def test_community_chws_record_the_twelve_activities_in_three_groups(api, db, period, new_workflow):
    with placed_in_community(db):
        log = api.post("/worklogs", "chw1", {"period_id": period["id"], "work_type": "SERVICES"})
        activity = offered(api, log["id"])[COMMUNITY_TB_KEY]
        assert activity["label_sw"] == "Shughuli za TB za jamii"
        assert activity["fields"] == activity["required_fields"] == KEYS
        assert [group["label_en"] for group in activity["groups"]] == [
            "Community sensitization", "Case detection and referral", "Treatment adherence and prevention"]
        assert sorted(key for group in activity["groups"] for key in group["fields"]) == sorted(KEYS)
        assert activity["unit_type"] == "PER_DAY"

        path = f"/worklogs/{log['id']}/entries/{a_weekday(period)}"
        values = dict(zip(KEYS, (2, 40, 30, 8, 6, 5, 5, 1, 3, 2, 4, 10)))
        api.put(path, "chw1", {"activity_key": COMMUNITY_TB_KEY, "hours_worked": 4,
                               "measures": {k: v for k, v in values.items() if k != KEYS[-1]}}, expect=422)  # all twelve needed
        saved = api.put(path, "chw1", {"activity_key": COMMUNITY_TB_KEY, "hours_worked": 4, "measures": values})
        entry = next(row for row in saved["entries"] if row["entry_date"] == str(a_weekday(period)))
        assert {k: float(v) for k, v in entry["measures"].items()} == values

        # A region's priced copy keeps the groups and the checks.
        rate = api.post("/rates", "tofficer1", {
            "cadre_id": log["cadre"]["id"], "region_id": log["assignment"]["region_id"], "item_type": "SERVICES",
            "template_key": COMMUNITY_TB_KEY, "label_en": "Community TB activities", "label_sw": "Shughuli za TB za jamii",
            "form_mode": "CASCADE", "rate_value": 100, "unit_type": "PER_DAY", "effective_start_date": period["start_date"],
        })
        priced = offered(api, log["id"])[rate["key"]]
        assert len(priced["groups"]) == 3 and priced["cascade_pairs"]
    # Back at the facility: no longer offered, but the day already recorded keeps it.
    assert rate["key"] not in offered(api, log["id"])
    assert COMMUNITY_TB_KEY in offered(api, log["id"])
