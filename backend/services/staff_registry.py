"""One authoritative identity per person. Rotations end the current assignment and start a new one."""
import csv
import io
import re
from datetime import date, timedelta
from typing import Optional

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from ..core.phones import same_number, tz_mobile
from ..core.national_id import identity
from ..core.tin import tin_number
from ..core import audit as system_audit
from ..core.roles import PROVIDER
from ..core.security import CurrentUser
from ..core.serialize import mask_payment_fields, to_dict
from ..core.settings import get_setting
from ..core.timeutil import local_today
from ..models import (
    Cadre,
    CommunityArea,
    Facility,
    Organization,
    Region,
    RosterImport,
    Section,
    Staff,
    StaffAssignment,
    StaffChangeRequest,
    Ward,
    District,
    utcnow,
    Role,
    User,
    UserRole,
)

# Changing these affects who pays, how much, or where; everyone requests them and a different HRH admin decides.
# A second HRH administrator decides changes to these, whoever asks: they decide who is paid, how much and where.
# The legal name and TIN appear on payment and tax files, so one person cannot change them alone either.
PAYMENT_CRITICAL_FIELDS = {"cadre_id", "salary_scale", "payment_method", "payment_provider", "payment_account", "verified_phone",
                           "first_name", "middle_name", "last_name", "tin_number"}
PHONE_PATTERN = re.compile(r"^\+?\d{9,15}$")


FACILITY_STAFF_TYPES = {"GOVERNMENT": "Government facility staff", "PROJECT": "Project facility staff"}


def services_only(db: Session, staff: Staff) -> bool:
    """Government facility staff HCPs are paid for Services only: no salary, so no Payroll timesheet, TIN or bank account."""
    return staff.facility_staff_type == "GOVERNMENT" and db.get(Cadre, staff.cadre_id).code == "HCP"


def check_facility_staff_type(db: Session, cadre_id: Optional[int], value: Optional[str], required: bool) -> Optional[str]:
    """An HCP is either a government facility's own staff or staff the project placed there; other cadres are neither."""
    cadre = db.get(Cadre, cadre_id) if cadre_id else None
    value = (value or "").strip().upper() or None
    if value and value not in FACILITY_STAFF_TYPES:
        raise HTTPException(status_code=422, detail="Facility staff type must be GOVERNMENT or PROJECT")
    if cadre is None or cadre.code != "HCP":
        if value:
            raise HTTPException(status_code=422, detail="Only HCP staff are Government or Project facility staff")
        return None
    if required and not value:
        raise HTTPException(status_code=422, detail="Choose whether this HCP is Government facility staff or Project facility staff")
    return value


def validate_changes(db: Session, staff: Staff, changes: dict) -> None:
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        hint = " (use the exit action to end employment)" if "status" in unknown else ""
        raise HTTPException(status_code=422, detail=f"Fields cannot be edited here: {sorted(unknown)}{hint}")
    if "cadre_id" in changes and not db.get(Cadre, changes["cadre_id"]):
        raise HTTPException(status_code=422, detail="Unknown cadre")
    if "verified_phone" in changes:
        try:
            phone = changes["verified_phone"] = tz_mobile(changes["verified_phone"])
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error))
        if db.query(Staff).filter(Staff.verified_phone.in_(same_number(phone)), Staff.id != staff.id).first():
            raise HTTPException(status_code=409, detail="Another staff member already has this phone")
    if "tin_number" in changes:
        changes["tin_number"] = _checked_tin(db, changes["tin_number"], staff.id)
    if "id_type" in changes or "id_number" in changes:
        # Both travel together; an existing ID can be corrected but not removed.
        changes["id_type"], changes["id_number"] = checked_identity(
            db, changes.get("id_type", staff.id_type), changes.get("id_number", staff.id_number), staff.id,
            required=staff.id_number is not None)
    if "facility_staff_type" in changes:
        changes["facility_staff_type"] = check_facility_staff_type(
            db, changes.get("cadre_id", staff.cadre_id), changes["facility_staff_type"], required=False)
    for name in ("first_name", "last_name"):
        if name in changes and not str(changes[name] or "").strip():
            raise HTTPException(status_code=422, detail=f"{name} cannot be empty")
    if changes.get("payment_method") not in (None, "MOBILE_WALLET", "BANK"):
        raise HTTPException(status_code=422, detail="payment_method must be MOBILE_WALLET or BANK")
    if "cadre_id" in changes or "payment_method" in changes:  # other edits must not be blocked by an older wallet on file
        check_payment_method(db, changes.get("cadre_id", staff.cadre_id), changes.get("payment_method", staff.payment_method))


def _checked_tin(db: Session, value, staff_id: Optional[int]) -> Optional[str]:
    """A valid TIN (or blank), not already on another staff record."""
    try:
        tin = tin_number(value)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    if tin and db.query(Staff.id).filter(Staff.tin_number == tin, Staff.id != (staff_id or -1)).first():
        raise HTTPException(status_code=409, detail="Another staff member already has this TIN. Check the number.")
    return tin


def checked_identity(db: Session, kind, number, staff_id: Optional[int], required: bool) -> tuple[Optional[str], Optional[str]]:
    """A valid National ID or Voter ID (or neither, when not required), not already on another staff record."""
    try:
        kind, number = identity(kind, number, required)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    if number and db.query(Staff.id).filter(Staff.id_type == kind, Staff.id_number == number, Staff.id != (staff_id or -1)).first():
        raise HTTPException(status_code=409, detail="Another staff member already has this ID number. Check the number.")
    return kind, number


def check_payment_method(db: Session, cadre_id: Optional[int], method: Optional[str]) -> None:
    """Cadres listed in the bank_only_cadres setting (HCP by default) are paid into a bank account only."""
    cadre = db.get(Cadre, cadre_id) if cadre_id else None
    if cadre and method and method != "BANK" and cadre.code in get_setting(db, "bank_only_cadres"):
        raise HTTPException(status_code=422, detail=f"{cadre.name} staff must be paid into a bank account, not a mobile wallet")
EDITABLE_FIELDS = {"first_name", "middle_name", "last_name", "occupation", "occupation_other", "tin_number",
                   "facility_staff_type", "id_type", "id_number"} | PAYMENT_CRITICAL_FIELDS


def apply_payment_correction(staff: Staff, changes: dict) -> None:
    """Once a provider has saved details, payments read those fields, so an approved correction must land there too."""
    if staff.payment_details_updated_at is None or not {"payment_account", "payment_provider", "payment_method"} & set(changes):
        return
    if staff.payment_method == "BANK":
        staff.bank_name = staff.payment_provider or staff.bank_name
        staff.bank_account_number = staff.payment_account or staff.bank_account_number
    elif staff.payment_method == "MOBILE_WALLET":
        staff.mobile_money_number = staff.payment_account or staff.mobile_money_number


def update_staff(db: Session, current: CurrentUser, staff: Staff, changes: dict, reason: Optional[str]) -> Staff:
    validate_changes(db, staff, changes)
    before = {k: getattr(staff, k) for k in changes}
    if changes.get("verified_phone") and before["verified_phone"] and changes["verified_phone"] != before["verified_phone"]:
        # Codes and payment notices now go to the new number; the old one is told, so a quiet swap is noticed.
        from . import notifications
        notifications.enqueue(db, "PHONE_CHANGED", None, before["verified_phone"], name=staff.first_name)
    for key, value in changes.items():
        setattr(staff, key, value)
    if "cadre_id" in changes and staff.facility_staff_type and db.get(Cadre, staff.cadre_id).code != "HCP":
        staff.facility_staff_type = None  # only HCP staff are Government or Project facility staff
    apply_payment_correction(staff, changes)
    system_audit.record(db, current, "staff", staff.id, "update", before=mask_payment_fields(before), after=mask_payment_fields(changes), reason=reason)
    return staff


def request_change(db: Session, current: CurrentUser, staff: Staff, changes: dict, reason: str) -> StaffChangeRequest:
    validate_changes(db, staff, changes)
    request = StaffChangeRequest(staff_id=staff.id, changes=jsonable_encoder(changes), reason=reason, requested_by=current.id)
    db.add(request)
    db.flush()
    system_audit.record(db, current, "staff_change_request", request.id, "create", after=mask_payment_fields(changes), reason=reason)
    return request


def rotate(db: Session, current: CurrentUser, staff: Staff, new: dict, effective: date, reason: str) -> StaffAssignment:
    """End the open assignment the day before `effective` and start a new one. History is preserved."""
    open_rows = db.query(StaffAssignment).filter(StaffAssignment.staff_id == staff.id, StaffAssignment.end_date.is_(None)).with_for_update().all()
    if len(open_rows) == 1 and open_rows[0].start_date == effective:
        from ..models import WorkLog
        assignment = open_rows[0]
        if db.query(WorkLog.id).filter_by(assignment_id=assignment.id).first():
            raise HTTPException(409, "This placement already has work logs. Choose a later effective date to change facility without rewriting its history.")
        before = to_dict(assignment)
        for key, value in new.items():
            setattr(assignment, key, value)
        system_audit.record(db, current, "staff_assignment", assignment.id, "correct_unused_placement",
                            before=before, after=to_dict(assignment), reason=reason)
        return assignment
    if len(open_rows) == 1 and effective < open_rows[0].start_date:
        return _move_placement_back(db, current, staff, open_rows[0], new, effective, reason)
    for row in open_rows:
        if row.start_date >= effective:
            raise HTTPException(status_code=422, detail=f"The current assignment starts on {row.start_date}; the rotation must be later")
        row.end_date = effective - timedelta(days=1)
        row.end_reason = reason
    assignment = StaffAssignment(staff_id=staff.id, start_date=effective, created_by=current.id, **new)
    db.add(assignment)
    db.flush()
    system_audit.record(db, current, "staff_assignment", assignment.id, "rotate", before=[to_dict(r) for r in open_rows], after=to_dict(assignment), reason=reason)
    return assignment


def _move_placement_back(db: Session, current: CurrentUser, staff: Staff, assignment: StaffAssignment, new: dict,
                         effective: date, reason: str) -> StaffAssignment:
    """A placement dated later than the person actually started (registered on the 10th, worked since the 26th of the
    month before): move it back to `effective`, with the details given, so that earlier month's timesheet can be made.
    Only the person's one placement, and only before any of its work is submitted: submitted work keeps its history."""
    from ..models import WorkLog
    start = assignment.start_date
    if db.query(StaffAssignment.id).filter(StaffAssignment.staff_id == staff.id, StaffAssignment.id != assignment.id).first():
        raise HTTPException(422, f"The current placement starts on {start} and follows an earlier one, so it cannot move before "
                                 f"{start}. A new placement must start after {start}.")
    if staff.employment_end_date and effective > staff.employment_end_date:
        raise HTTPException(422, "The placement cannot start after the employment end date.")
    logs = db.query(WorkLog.status).filter(WorkLog.assignment_id == assignment.id).all()
    if any(status != "DRAFT" for (status,) in logs):
        raise HTTPException(409, f"Work under the current placement (from {start}) is already submitted, so its dates are "
                                 f"protected. A new placement must start after {start}.")
    if logs and any(getattr(assignment, key) != value for key, value in new.items()):
        raise HTTPException(409, f"The provider has started a timesheet under the current placement. Move the start date "
                                 f"back with the same placement (Correct start date), then rotate after {start} if the place changed.")
    before = {**to_dict(assignment), "employment_start_date": staff.employment_start_date}
    for key, value in new.items():
        setattr(assignment, key, value)
    assignment.start_date = effective
    if not staff.employment_start_date or staff.employment_start_date > effective:
        staff.employment_start_date = effective
    system_audit.record(db, current, "staff_assignment", assignment.id, "move_placement_back", before=before,
                        after={**to_dict(assignment), "employment_start_date": staff.employment_start_date}, reason=reason)
    return assignment


def exit_staff(db: Session, current: CurrentUser, staff: Staff, end_date: date, reason: str) -> None:
    staff.status, staff.employment_end_date = "EXITED", end_date
    # A provider-only login goes with the job. Anyone with another role keeps that role's access.
    user = db.get(User, staff.user_id) if staff.user_id else None
    if user and end_date <= local_today() and {name for name, in db.query(Role.name).join(UserRole, UserRole.role_id == Role.id).filter(UserRole.user_id == user.id)} <= {PROVIDER}:
        user.is_active = False
    for row in db.query(StaffAssignment).filter(StaffAssignment.staff_id == staff.id, StaffAssignment.end_date.is_(None)):
        row.end_date = max(end_date, row.start_date)
        row.end_reason = f"Exit: {reason}"
    system_audit.record(db, current, "staff", staff.id, "exit", after={"end_date": end_date}, reason=reason)


ROSTER_COLUMNS = ["first_name", "middle_name", "last_name", "phone", "id_type", "id_number", "tin_number", "cadre", "occupation", "facility_staff_type", "salary_scale", "region",
                  "district", "ward", "facility", "community_area", "section", "organization", "start_date", "bank_name", "bank_account",
                  "username", "account_roles", "create_account"]
ROSTER_REQUIRED = ["first_name", "last_name", "phone", "cadre", "region", "start_date"]


def facility_for_name(db: Session, ward_id: int, name: str) -> Facility:
    """Facilities are typed by hand: reuse the ward's facility with the same name (any case), otherwise register it."""
    name = " ".join(name.split())
    facility = db.query(Facility).filter(Facility.ward_id == ward_id, func.lower(Facility.name) == name.lower()).first()
    if not facility:
        facility = Facility(ward_id=ward_id, name=name)
        db.add(facility)
        db.flush()
    return facility


def _bank_cells(row) -> Optional[tuple[str, str]]:
    """A row's bank_name and bank_account: both or neither. The account keeps its digits only."""
    from ..core.bank import account_number, bank_text
    name, account = bank_text(str(row.get("bank_name") or "")), account_number(row.get("bank_account"))
    if bool(name) != bool(account):
        raise ValueError("Give bank_name and bank_account together, or leave both blank")
    return (name, account) if name else None


def _staff_type_cell(value: Optional[str]) -> Optional[str]:
    """Roster cells may say GOVERNMENT / PROJECT or spell out "Government facility staff"."""
    text = (value or "").strip().upper()
    for code in FACILITY_STAFF_TYPES:
        if text.startswith(code[:3]):  # GOV…, PRO…
            return code
    return text or None


def import_roster(db: Session, current: CurrentUser, filename: str, content: str, source: str, allowed_region_ids: Optional[set[int]],
                  create_accounts: bool = False) -> RosterImport:
    """Create staff (or, for an existing phone number, record a rotation) from an approved roster CSV.

    Rows are validated individually; a bad row is reported and skipped. Matching by verified phone keeps one
    identity per person. With create_accounts, each person without a sign-in account gets one (see roster_accounts);
    the temporary passwords are returned once on result.accounts and never stored.
    """
    from . import roster_accounts
    from ..core.roles import SYSTEM_ADMIN
    may_create_accounts = current.unrestricted or SYSTEM_ADMIN in current.roles
    reader = csv.DictReader(io.StringIO(content.lstrip("﻿")))
    missing = set(ROSTER_REQUIRED) - set(reader.fieldnames or [])
    if missing:
        raise HTTPException(status_code=422, detail=f"Missing required columns: {sorted(missing)}. Expected: {ROSTER_COLUMNS}")

    def lookup(model, name, **parent):
        if not (name and name.strip()):
            return None
        return db.query(model).filter(func.lower(model.name) == name.strip().lower(), *(getattr(model, k) == v for k, v in parent.items())).first()

    def lookup_any(model, name):
        return lookup(model, name)

    def optional_id(model, name, **parent):
        row = lookup(model, name, **parent)
        if name and name.strip() and not row:
            raise ValueError(f"Unknown {model.__tablename__[:-1]} '{name}'")
        return row.id if row else None

    result = RosterImport(filename=filename, enrollment_source=source, uploaded_by=current.id, errors=[], total_rows=0, created_count=0, updated_count=0, error_count=0)
    errors, accounts, usernames = [], [], set()
    from .roster_template import MAX_ROWS
    for row in reader:
        line_no = reader.line_num  # the row number in the file, even after empty lines
        result.total_rows += 1
        if result.total_rows > MAX_ROWS:
            raise HTTPException(413, f"The file has more than {MAX_ROWS:,} rows; split it and import the parts")
        outcome, made = None, None  # counted only once the whole row has gone in
        try:
            with db.begin_nested():
                cadre = db.query(Cadre).filter(Cadre.code == (row.get("cadre") or "").strip().upper()).first()
                region = lookup_any(Region, row.get("region"))
                if not cadre:
                    raise ValueError(f"Unknown cadre '{row.get('cadre')}'")
                if not region:
                    raise ValueError(f"Unknown region '{row.get('region')}'")
                if allowed_region_ids is not None and region.id not in allowed_region_ids:
                    raise ValueError(f"Region '{region.name}' is outside your administrative scope")
                # Ward names repeat across the country, so each level is looked up inside its parent.
                district_id = optional_id(District, row.get("district"), region_id=region.id)
                ward_id = optional_id(Ward, row.get("ward"), district_id=district_id) if district_id else None
                if (row.get("ward") or "").strip() and not district_id:
                    raise ValueError("Give the district together with the ward")
                facility_name = (row.get("facility") or "").strip()
                if facility_name and not ward_id:
                    raise ValueError("Give the district and ward together with the facility")
                facility = facility_for_name(db, ward_id, facility_name) if facility_name else None
                org = lookup_any(Organization, row.get("organization"))
                if row.get("organization") and not org:
                    raise ValueError(f"Unknown organization '{row.get('organization')}'")
                section = (row.get("section") or "").strip().upper() or None
                if section and not db.get(Section, section):
                    raise ValueError(f"Unknown section '{section}'")
                start = date.fromisoformat(row["start_date"].strip())
                phone = tz_mobile(row["phone"])  # rosters often write 0712 345 678; saved as +255712345678
                assignment = {
                    "region_id": region.id,
                    "district_id": district_id,
                    "ward_id": ward_id,
                    "facility_id": facility.id if facility else None,
                    "community_area_id": optional_id(CommunityArea, row.get("community_area")) if row.get("community_area") else None,
                    "section": section,
                    "organization_id": org.id if org else None,
                }
                staff = db.query(Staff).filter(Staff.verified_phone.in_(same_number(phone))).first()
                tin = _checked_tin(db, row.get("tin_number"), staff.id if staff else None)
                # The National ID (or Voter ID) and the TIN may be left blank and added later on the staff record. A number
                # that is given must be valid and belong to no one else.
                id_kind, id_no = checked_identity(db, row.get("id_type"), row.get("id_number"), staff.id if staff else None,
                                                  required=False)
                bank = _bank_cells(row)
                if staff:
                    current_row = db.query(StaffAssignment).filter(StaffAssignment.staff_id == staff.id, StaffAssignment.end_date.is_(None)).first()
                    # A regional admin may only change people who currently work in their own region.
                    outside = allowed_region_ids is not None and (current_row is None or current_row.region_id not in allowed_region_ids)
                    if tin and staff.tin_number != tin:
                        if outside:
                            raise ValueError("This phone belongs to a staff member outside your administrative region")
                        if staff.tin_number:  # a correction is made on the staff record, where it is audited with a reason
                            raise ValueError("This person already has a different TIN on file; correct it on their staff record")
                        staff.tin_number = tin  # a TIN given for someone who had none is filled in
                        system_audit.record(db, current, "staff", staff.id, "update", after={"tin_number": tin},
                                            reason=f"Roster import {filename} line {line_no}")
                    if id_no and (staff.id_type, staff.id_number) != (id_kind, id_no):
                        if outside:
                            raise ValueError("This phone belongs to a staff member outside your administrative region")
                        if staff.id_number:  # a correction is made on the staff record, where it is audited with a reason
                            raise ValueError("This person already has a different ID number on file; correct it on their staff record")
                        staff.id_type, staff.id_number = id_kind, id_no
                        system_audit.record(db, current, "staff", staff.id, "update", after=mask_payment_fields({"id_type": id_kind, "id_number": id_no}),
                                            reason=f"Roster import {filename} line {line_no}")
                    if bank and (staff.bank_name, staff.bank_account_number) != bank:
                        if outside:
                            raise ValueError("This phone belongs to a staff member outside your administrative region")
                        if staff.bank_account_number:  # a change is made on the staff record, where it is audited with a reason
                            raise ValueError("This person already has different bank details on file; change them on their staff record")
                        staff.bank_name, staff.bank_account_number = bank  # bank details given for someone who had none
                        system_audit.record(db, current, "staff", staff.id, "update",
                                            after=mask_payment_fields({"bank_name": bank[0], "bank_account_number": bank[1]}),
                                            reason=f"Roster import {filename} line {line_no}")
                    if current_row and all(getattr(current_row, k) == v for k, v in assignment.items()):
                        pass  # same place
                    else:
                        if outside:
                            raise ValueError("This phone belongs to a staff member outside your administrative region")
                        rotate(db, current, staff, assignment, start, f"Roster import {filename} line {line_no}")
                        outcome = "updated"
                else:
                    staff = Staff(
                        cadre_id=cadre.id,
                        first_name=row["first_name"].strip(),
                        middle_name=(row.get("middle_name") or "").strip() or None,
                        last_name=row["last_name"].strip(),
                        verified_phone=phone,
                        tin_number=tin,
                        bank_name=bank[0] if bank else None,
                        bank_account_number=bank[1] if bank else None,
                        id_type=id_kind,
                        id_number=id_no,
                        occupation=(row.get("occupation") or "").strip() or None,
                        facility_staff_type=check_facility_staff_type(db, cadre.id, _staff_type_cell(row.get("facility_staff_type")), required=False),
                        salary_scale=(row.get("salary_scale") or "").strip() or None,
                        employment_start_date=start,
                        enrollment_source=source,
                        created_by=current.id,
                    )
                    db.add(staff)
                    from . import notifications
                    notifications.welcome(db, None, staff.verified_phone, staff.first_name)
                    db.flush()
                    db.add(StaffAssignment(staff_id=staff.id, start_date=start, created_by=current.id, **assignment))
                    outcome = "created"
                # The create_account column picks the person: YES or NO, and a blank cell follows the import's tick box.
                if roster_accounts.wants_account(row.get("create_account"), create_accounts) and not staff.user_id:
                    if not may_create_accounts:
                        raise ValueError("Only a system administrator can create sign-in accounts. Leave create_account "
                                         "blank or NO, or ask a system administrator to import this row")
                    roles = roster_accounts.roles_from_cell(row.get("account_roles"), assignment["facility_id"])
                    made = roster_accounts.create(db, current, staff, roles, assignment["facility_id"], usernames, filename, line_no,
                                                  username=row.get("username"))
            if outcome == "created":
                result.created_count += 1
            elif outcome == "updated":
                result.updated_count += 1
            if made:
                accounts.append(made)
        except DataError:
            errors.append({"line": line_no, "error": "A value is too long"})
        except (ValueError, KeyError, AttributeError, HTTPException) as e:
            detail = e.detail if isinstance(e, HTTPException) else ("A required cell is empty" if isinstance(e, AttributeError) else str(e))
            errors.append({"line": line_no, "error": detail})
    result.error_count = len(errors)
    result.errors = errors
    db.add(result)
    db.flush()
    system_audit.record(db, current, "roster_import", result.id, "import", after={"file": filename, "created": result.created_count, "updated": result.updated_count, "errors": result.error_count,
                                                                             "accounts_created": len(accounts)})
    result.accounts = accounts  # not a column: the passwords live only in this response
    return result


def decide_change_request(db: Session, current: CurrentUser, request: StaffChangeRequest, approve: bool, comment: Optional[str]) -> None:
    if request.status != "PENDING":
        raise HTTPException(status_code=409, detail="This request was already decided")
    if request.requested_by == current.id:
        raise HTTPException(status_code=403, detail="You cannot decide your own change request")
    request.status = "APPROVED" if approve else "REJECTED"
    request.decided_by, request.decided_at, request.decision_comment = current.id, utcnow(), comment
    if approve:
        update_staff(db, current, db.get(Staff, request.staff_id), request.changes, f"Change request #{request.id}: {request.reason}")
    system_audit.record(db, current, "staff_change_request", request.id, request.status.lower(), reason=comment)
