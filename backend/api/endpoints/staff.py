from datetime import date
import re
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core import audit as system_audit
from ...core.roles import CENTRAL_ADMIN, CSO_FINANCE, FHI360_FINANCE, PROVIDER, REGIONAL_ADMIN, SYSTEM_ADMIN
from ...core.security import CurrentUser, get_current_user, hash_password, require_roles, username_taken
from ...core.phones import same_number, tz_mobile
from ...core.national_id import mask_id
from ...core.tin import mask_tin, tin_number
from ...core.bank import bank_text
from ...core.serialize import mask_payment_fields, mask_phone, to_dict
from ...core.timeutil import local_today
from ...core.uploads import read_csv_upload, read_upload_bytes
from ...db.session import get_db
from ...models import Cadre, CommunityArea, CSORegionAssignment, District, Facility, Organization, Role, RosterImport, Section, Staff, StaffAssignment, StaffChangeRequest, User, UserRole, Ward, WorkLog, WorkLogEntry
from ...services import roster_template, staff_registry as reg
from ...services.forms import assignment_out
from ...services.scope import current_assignment, staff_visibility

router = APIRouter()
ADMINS = (CENTRAL_ADMIN, REGIONAL_ADMIN)


class AssignmentIn(BaseModel):
    region_id: int
    district_id: Optional[int] = None
    ward_id: Optional[int] = None
    facility_id: Optional[int] = None
    # Facilities are typed by hand; the name is matched within the ward or registered there.
    facility_name: Optional[str] = Field(default=None, max_length=255)
    community_area_id: Optional[int] = None
    section: Optional[str] = None
    organization_id: Optional[int] = None


ACCOUNT_NUMBER = re.compile(r"^[0-9]{6,34}$")  # as on the provider's own payment-details form


class StaffCreate(BaseModel):
    cadre_id: int
    first_name: str = Field(min_length=1, max_length=100)
    middle_name: Optional[str] = Field(default=None, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    verified_phone: str = Field(min_length=9, max_length=20)

    @field_validator("verified_phone")
    @classmethod
    def active_mobile(cls, value):
        return tz_mobile(value)
    tin_number: Optional[str] = Field(default=None, max_length=20)

    @field_validator("tin_number")
    @classmethod
    def valid_tin(cls, value):
        return tin_number(value)
    # Identity document, required at registration: NIDA (National ID) or VOTER (Voter ID), with its number.
    id_type: Optional[str] = Field(default=None, max_length=20)
    id_number: Optional[str] = Field(default=None, max_length=40)
    # Payroll is paid by the CSO into this account; Services go to the verified phone's mobile wallet.
    bank_name: Optional[str] = Field(default=None, max_length=100)
    bank_account_number: Optional[str] = Field(default=None, max_length=40)
    bank_branch: Optional[str] = Field(default=None, max_length=100)

    @field_validator("bank_name", "bank_branch")
    @classmethod
    def trimmed(cls, value):
        return bank_text(value)

    @field_validator("bank_account_number")
    @classmethod
    def account_number(cls, value):
        digits = re.sub(r"[\s\-]", "", value or "")
        if digits and not ACCOUNT_NUMBER.fullmatch(digits):
            raise ValueError("Bank account number: 6 to 34 digits, as on the bank statement.")
        return digits or None
    occupation: Optional[str] = Field(default=None, max_length=100)
    occupation_other: Optional[str] = Field(default=None, max_length=100)
    # HCP only, and required for an HCP: GOVERNMENT or PROJECT facility staff
    facility_staff_type: Optional[str] = Field(default=None, max_length=20)
    salary_scale: Optional[str] = None
    employment_start_date: date
    enrollment_source: str = Field(default="MANUAL", pattern="^(ROSTER_IMPORT|ENGAGEMENT_LIST|MANUAL)$")
    payment_method: Optional[str] = None
    payment_provider: Optional[str] = None
    payment_account: Optional[str] = None
    assignment: AssignmentIn


class StaffUpdate(BaseModel):
    changes: dict
    reason: str = Field(min_length=3, max_length=1000)

class StartDateCorrection(BaseModel):
    start_date: date
    update_initial_assignment: bool = False
    reason: str = Field(min_length=3, max_length=1000)


class RotateIn(BaseModel):
    effective_date: date
    reason: str = Field(min_length=3, max_length=1000)
    assignment: AssignmentIn


class ExitIn(BaseModel):
    end_date: date
    reason: str = Field(min_length=3, max_length=1000)


class LoginIn(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    temporary_password: str = Field(min_length=8, max_length=72)


class DecisionIn(BaseModel):
    approve: bool
    comment: Optional[str] = Field(default=None, max_length=1000)


def _admin_region_ok(current: CurrentUser, region_id: Optional[int]) -> bool:
    return CENTRAL_ADMIN in current.roles or (REGIONAL_ADMIN in current.roles and region_id in current.scope_values("region_id"))


def _get(db: Session, current: CurrentUser, staff_id: int) -> Staff:
    staff = db.query(Staff).filter(Staff.id == staff_id, staff_visibility(current)).first()
    if not staff:
        raise HTTPException(status_code=404, detail="Staff member not found")
    return staff


def _sees_contact(current: CurrentUser) -> bool:
    return current.has_any(CENTRAL_ADMIN, REGIONAL_ADMIN, SYSTEM_ADMIN, FHI360_FINANCE, CSO_FINANCE)


def _summary(db: Session, current: CurrentUser, s: Staff) -> dict:
    a = current_assignment(db, s.id, local_today())
    return {
        "id": s.id,
        "legal_name": s.legal_name,
        "cadre": db.get(Cadre, s.cadre_id).code,
        "occupation": s.occupation,
        "facility_staff_type": s.facility_staff_type,
        "status": s.status,
        "phone": s.verified_phone if _sees_contact(current) else mask_phone(s.verified_phone),
        "has_login": s.user_id is not None,
        "enrollment_source": s.enrollment_source,
        "current_assignment": assignment_out(db, a),
    }


def _check_admin_for_staff(db: Session, current: CurrentUser, staff: Staff) -> None:
    a = current_assignment(db, staff.id, local_today()) or db.query(StaffAssignment).filter(StaffAssignment.staff_id == staff.id).order_by(StaffAssignment.start_date.desc()).first()
    if not _admin_region_ok(current, a.region_id if a else None):
        raise HTTPException(status_code=403, detail="This staff member is outside your administrative region")


def _assignment_columns(db: Session, body: AssignmentIn) -> dict:
    """Check the placement hangs together and turn a typed facility name into its facility row."""
    if body.section and not db.get(Section, body.section):
        raise HTTPException(status_code=422, detail="Unknown section")
    district = db.get(District, body.district_id) if body.district_id else None
    if body.district_id and (not district or district.region_id != body.region_id):
        raise HTTPException(status_code=422, detail="The district is not in the chosen region")
    ward = db.get(Ward, body.ward_id) if body.ward_id else None
    if body.ward_id and (not ward or not district or ward.district_id != district.id):
        raise HTTPException(status_code=422, detail="The ward is not in the chosen district")
    columns = body.model_dump(exclude={"facility_name"})
    name = (body.facility_name or "").strip()
    if name:
        if not ward:
            raise HTTPException(status_code=422, detail="Choose the district and ward before entering the facility name")
        columns["facility_id"] = reg.facility_for_name(db, ward.id, name).id
    elif body.facility_id:
        facility = db.get(Facility, body.facility_id)
        if not facility or (body.ward_id and facility.ward_id != body.ward_id):
            raise HTTPException(status_code=422, detail="The facility is not in the chosen ward")
    # Every part of the placement must be in the chosen region: the reviewers of that place approve this person's work.
    if columns.get("facility_id"):
        region = (db.query(District.region_id).join(Ward, Ward.district_id == District.id).join(Facility, Facility.ward_id == Ward.id)
                  .filter(Facility.id == columns["facility_id"]).scalar())
        if region != body.region_id:
            raise HTTPException(status_code=422, detail="The facility is not in the chosen region")
    if body.community_area_id:
        area = db.get(CommunityArea, body.community_area_id)
        area_district = db.get(District, area.district_id) if area and area.district_id else None
        area_ward = db.get(Ward, area.ward_id) if area and area.ward_id else None
        area_region = area_district.region_id if area_district else (db.get(District, area_ward.district_id).region_id if area_ward else None)
        if not area or area_region not in (None, body.region_id):
            raise HTTPException(status_code=422, detail="The community area is not in the chosen region")
    if body.organization_id:
        org = db.get(Organization, body.organization_id)
        if not org or not org.is_active or org.type != "CSO":
            raise HTTPException(status_code=422, detail="Choose an active CSO as the implementing organization")
        if not db.query(CSORegionAssignment.id).filter_by(organization_id=org.id, region_id=body.region_id, is_active=True).first():
            raise HTTPException(status_code=422, detail=f"{org.name} is not assigned to work in this region. Assign the CSO to the region first (Organizations).")
    return columns


@router.get("")
def list_staff(
    search: Optional[str] = Query(default=None, max_length=100),
    status: Optional[str] = None,
    cadre: Optional[str] = None,
    db: Session = Depends(get_db),
    current: CurrentUser = Depends(get_current_user),
):
    query = db.query(Staff).filter(staff_visibility(current))
    if search:
        # % and _ typed in the search box are matched as themselves, not as wildcards.
        like = "%" + search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        matches = [Staff.first_name.ilike(like, escape="\\"), Staff.last_name.ilike(like, escape="\\")]
        if _sees_contact(current):  # others see masked phones, so searching by digits would reveal them
            matches.append(Staff.verified_phone.ilike(like, escape="\\"))
        query = query.filter(or_(*matches))
    if status:
        query = query.filter(Staff.status == status)
    if cadre:
        query = query.join(Cadre, Cadre.id == Staff.cadre_id).filter(Cadre.code == cadre)
    return [_summary(db, current, s) for s in query.order_by(Staff.last_name, Staff.first_name).limit(500)]


@router.get("/imports")
def list_imports(db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    return [to_dict(r) for r in db.query(RosterImport).order_by(RosterImport.id.desc()).limit(50)]


@router.post("/import", status_code=201)
def import_roster(
    response: Response,
    file: UploadFile = File(...),
    enrollment_source: str = Form("ROSTER_IMPORT"),
    create_accounts: bool = Form(False),
    db: Session = Depends(get_db),
    current: CurrentUser = Depends(require_roles(*ADMINS)),
):
    if enrollment_source not in ("ROSTER_IMPORT", "ENGAGEMENT_LIST"):
        raise HTTPException(status_code=422, detail="enrollment_source must be ROSTER_IMPORT or ENGAGEMENT_LIST")
    if create_accounts and not (current.unrestricted or SYSTEM_ADMIN in current.roles):
        raise HTTPException(status_code=403, detail="Only a system administrator can create sign-in accounts. Import without that option.")
    allowed = None if CENTRAL_ADMIN in current.roles else current.scope_values("region_id")
    if (file.filename or "").lower().endswith(".xlsx"):
        content = roster_template.xlsx_to_csv(read_upload_bytes(file))
    else:
        content = read_csv_upload(file)
    result = reg.import_roster(db, current, file.filename or "roster.csv", content, enrollment_source, allowed, create_accounts)
    accounts = result.accounts
    db.commit()
    out = to_dict(result)
    if create_accounts or accounts:  # the create_account column can ask for accounts without the tick box
        from ...services import roster_accounts
        # The temporary passwords are in this response only, so it must not be cached anywhere.
        response.headers["Cache-Control"] = "no-store"
        out["accounts"] = accounts
        out["accounts_file"] = roster_accounts.workbook(accounts, result.filename) if accounts else None
        out["accounts_filename"] = f"hrh-accounts-import-{result.id}.xlsx"
    return out


@router.get("/import-template")
def import_template():
    return {"columns": reg.ROSTER_COLUMNS, "required": reg.ROSTER_REQUIRED}


@router.get("/import-template.xlsx")
def import_template_workbook(db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    """The Excel template, with dropdowns and the accepted places limited to the administrator's regions."""
    allowed = None if CENTRAL_ADMIN in current.roles else current.scope_values("region_id")
    content = roster_template.build_template(db, allowed)
    return Response(content, media_type=roster_template.XLSX_MEDIA,
                    headers={"Content-Disposition": 'attachment; filename="hrh-roster-template.xlsx"'})


@router.get("/change-requests")
def change_requests(status: str = "PENDING", db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS, CSO_FINANCE))):
    query = db.query(StaffChangeRequest).filter(StaffChangeRequest.status == status)
    if not current.has_any(*ADMINS):
        query = query.filter(StaffChangeRequest.requested_by == current.id)
    out = []
    for r in query.order_by(StaffChangeRequest.id.desc()).limit(200):
        staff = db.get(Staff, r.staff_id)
        if current.has_any(*ADMINS) and r.requested_by != current.id:
            try:
                _check_admin_for_staff(db, current, staff)  # regional admins see only their region's requests
            except HTTPException:
                continue
        out.append({**to_dict(r), "staff_name": staff.legal_name, "requested_by_name": db.get(User, r.requested_by).full_name})
    return out


@router.post("/change-requests/{request_id}/decide")
def decide(request_id: int, body: DecisionIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    request = db.query(StaffChangeRequest).filter(StaffChangeRequest.id == request_id).with_for_update().first()
    if not request:
        raise HTTPException(status_code=404, detail="Request not found")
    _check_admin_for_staff(db, current, db.get(Staff, request.staff_id))
    reg.decide_change_request(db, current, request, body.approve, body.comment)
    db.commit()
    return to_dict(request)


def new_staff_record(db: Session, current: CurrentUser, body: StaffCreate) -> Staff:
    """Register one staff identity with its first assignment (flushed, not committed). Shared with user enrollment."""
    if not db.get(Cadre, body.cadre_id):
        raise HTTPException(status_code=422, detail="Unknown cadre")
    body.facility_staff_type = reg.check_facility_staff_type(db, body.cadre_id, body.facility_staff_type, required=True)
    if body.payment_method not in (None, "MOBILE_WALLET", "BANK"):
        raise HTTPException(status_code=422, detail="payment_method must be MOBILE_WALLET or BANK")
    reg.check_payment_method(db, body.cadre_id, body.payment_method)
    assignment = _assignment_columns(db, body.assignment)
    if db.query(Staff).filter(Staff.verified_phone.in_(same_number(body.verified_phone))).first():
        raise HTTPException(status_code=409, detail="A staff member with this phone already exists. Use a rotation instead of creating a second identity.")
    # The National ID (or Voter ID) and the TIN are optional: they can be added on the staff record later. A number that
    # is given must be valid and belong to no one else.
    body.id_type, body.id_number = reg.checked_identity(db, body.id_type, body.id_number, None, required=False)
    # Bank details are optional too (added later on the staff record); the CSO cannot pay a salary or CHW allowance
    # without them, and Regional Finance sees who is missing them before signing the month. A bank account is given whole.
    missing = [label for label, value in (("bank name", body.bank_name),
                                          ("bank account number", body.bank_account_number)) if not value]
    if len(missing) == 1:
        raise HTTPException(status_code=422, detail=f"Enter the {missing[0]} too, or leave both bank fields blank and add them later.")
    if body.tin_number and db.query(Staff.id).filter(Staff.tin_number == body.tin_number).first():
        raise HTTPException(status_code=409, detail="Another staff member already has this TIN. Check the number.")
    staff = Staff(**body.model_dump(exclude={"assignment"}), created_by=current.id)
    db.add(staff)
    db.flush()
    db.add(StaffAssignment(staff_id=staff.id, start_date=body.employment_start_date, created_by=current.id, **assignment))
    system_audit.record(db, current, "staff", staff.id, "create", after=mask_payment_fields(body.model_dump(mode="json", exclude={"payment_account"})))
    from ...services import notifications
    notifications.welcome(db, None, staff.verified_phone, staff.first_name)
    return staff


@router.post("", status_code=201)
def create_staff(body: StaffCreate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    if not _admin_region_ok(current, body.assignment.region_id):
        raise HTTPException(status_code=403, detail="That region is outside your administrative scope")
    staff = new_staff_record(db, current, body)
    db.commit()
    return _summary(db, current, staff)


@router.get("/{staff_id}")
def get_staff(staff_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    from ...services import provider_payment_details as pd
    staff = _get(db, current, staff_id)
    assignments = db.query(StaffAssignment).filter(StaffAssignment.staff_id == staff.id).order_by(StaffAssignment.start_date.desc()).all()
    admin_in_scope = CENTRAL_ADMIN in current.roles or (
        REGIONAL_ADMIN in current.roles and any(a.region_id in current.scope_values("region_id") and a.end_date is None for a in assignments)
    )
    visible = pd.visible_details(db, current, staff)
    sees_payment = len(visible) > 1 or admin_in_scope
    own_profile = current.staff_id == staff.id
    legacy_allowed = own_profile or admin_in_scope or (
        staff.payment_method == "BANK" and "bank_account_number" in visible
    ) or (staff.payment_method == "MOBILE_WALLET" and "mobile_money_number" in visible)
    legacy_values = {key: getattr(staff, key) for key in pd.LEGACY_FIELDS}
    if legacy_allowed:
        effective = pd.details(staff)
        legacy_values["payment_account"] = (effective["bank_account_number"] if staff.payment_method == "BANK"
                                            else effective["mobile_money_number"])
        if staff.payment_method == "BANK":
            legacy_values["payment_provider"] = effective["bank_name"]
        pays = (staff.payment_method == "BANK" and "bank_account_number" in visible) or (
            staff.payment_method == "MOBILE_WALLET" and "mobile_money_number" in visible)
        if not own_profile and not pays:
            # Administrators manage the record but do not pay: they see the last digits only. Changes still go through
            # a change request that another administrator decides.
            from ...core.serialize import mask_account
            legacy_values["payment_account"] = mask_account(legacy_values["payment_account"])
    out = {
        **to_dict(staff, exclude=(*pd.FIELDS, *pd.LEGACY_FIELDS, "payment_details_updated_at")),
        **{key: value for key, value in visible.items() if key != "staff_id"},
        **(legacy_values if legacy_allowed else {}),
        "legal_name": staff.legal_name,
        "cadre": db.get(Cadre, staff.cadre_id).code,
        "verified_phone": staff.verified_phone if _sees_contact(current) or current.staff_id == staff.id else mask_phone(staff.verified_phone),
        "tin_number": staff.tin_number if _sees_contact(current) or current.staff_id == staff.id else mask_tin(staff.tin_number),
        "id_number": staff.id_number if _sees_contact(current) or current.staff_id == staff.id else mask_id(staff.id_number),
        "assignments": [{**assignment_out(db, a), "end_reason": a.end_reason, "is_primary": a.is_primary} for a in assignments],
        "username": db.get(User, staff.user_id).username if staff.user_id else None,
    }
    if _sees_contact(current):  # did the last SMS reach this number? (a failed welcome means a wrong or inactive number)
        from ...services import notifications
        out["phone_check"] = notifications.phone_check(db, staff.verified_phone)
    if sees_payment and not own_profile:
        system_audit.record(db, current, "staff", staff.id, "view_payment_details")
        db.commit()
    return out


@router.patch("/{staff_id}/start-date")
def correct_start_date(staff_id: int, body: StartDateCorrection, db: Session = Depends(get_db),
                       current: CurrentUser = Depends(require_roles(*ADMINS))):
    if len(body.reason.strip()) < 3:
        raise HTTPException(422, "Give a reason of at least three non-padding characters.")
    staff = _get(db, current, staff_id)
    _check_admin_for_staff(db, current, staff)
    # Match the log -> staff lock order used when saving provider work.
    db.query(WorkLog).filter_by(staff_id=staff.id).with_for_update().all()
    db.query(Staff).filter_by(id=staff.id).populate_existing().with_for_update().one()
    assignments = db.query(StaffAssignment).filter_by(staff_id=staff.id).order_by(
        StaffAssignment.start_date, StaffAssignment.id
    ).with_for_update().all()
    first = assignments[0] if assignments else None
    if staff.employment_end_date and body.start_date > staff.employment_end_date:
        raise HTTPException(422, "The employment start date cannot be after the employment end date.")
    if db.query(WorkLogEntry.id).join(WorkLog, WorkLog.id == WorkLogEntry.work_log_id).filter(
        WorkLog.staff_id == staff.id, WorkLogEntry.entry_date < body.start_date
    ).first():
        raise HTTPException(409, "This start date would exclude an existing workday. Choose a date on or before the first recorded workday.")
    if first and not body.update_initial_assignment and body.start_date > first.start_date:
        raise HTTPException(422, "The employment start date cannot be after the initial placement start date. Select the option to correct both dates.")
    if body.update_initial_assignment:
        if not first:
            raise HTTPException(422, "There is no initial placement to update.")
        if not _admin_region_ok(current, first.region_id):
            raise HTTPException(403, "The initial placement is outside your administrative region.")
        if first.end_date and body.start_date > first.end_date:
            raise HTTPException(422, "The initial placement start cannot be after its end date.")
        if any(a.id != first.id and a.start_date <= body.start_date for a in assignments):
            raise HTTPException(422, "This date would overlap a later placement. Use Rotate assignment for changes of placement.")
        # An approved/paid log must retain the historical placement used at submission.
        if first.start_date != body.start_date and db.query(WorkLog.id).filter(
            WorkLog.assignment_id == first.id, WorkLog.status != "DRAFT"
        ).first():
            raise HTTPException(409, "Submitted work records use the initial placement. Its dates are protected; leave the placement option unchecked to correct employment only.")
    before = {"employment_start_date": staff.employment_start_date,
              "initial_assignment_start": first.start_date if first else None}
    staff.employment_start_date = body.start_date
    if body.update_initial_assignment:
        first.start_date = body.start_date
    system_audit.record(db, current, "staff", staff.id, "correct_start_date", before=before,
                        after={"employment_start_date": staff.employment_start_date,
                               "initial_assignment_start": first.start_date if first else None},
                        reason=body.reason.strip())
    db.commit()
    return {"applied": True}


@router.patch("/{staff_id}")
def update_staff(staff_id: int, body: StaffUpdate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS, CSO_FINANCE))):
    """Names and occupation change directly. Payment-critical fields always become a change request that a
    different HRH admin decides, whoever asks, so no single person can redirect a payment."""
    staff = _get(db, current, staff_id)
    if current.has_any(*ADMINS):
        _check_admin_for_staff(db, current, staff)
    critical = {k: v for k, v in body.changes.items() if k in reg.PAYMENT_CRITICAL_FIELDS}
    direct = {k: v for k, v in body.changes.items() if k not in reg.PAYMENT_CRITICAL_FIELDS}
    if direct:
        reg.update_staff(db, current, staff, direct, body.reason)
    request = reg.request_change(db, current, staff, critical, body.reason) if critical else None
    db.commit()
    return {"applied": bool(direct), "change_request_id": request.id if request else None, "staff": _summary(db, current, staff)}


@router.post("/{staff_id}/rotate")
def rotate(staff_id: int, body: RotateIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    staff = _get(db, current, staff_id)
    _check_admin_for_staff(db, current, staff)
    if not _admin_region_ok(current, body.assignment.region_id):
        raise HTTPException(status_code=403, detail="The new region is outside your administrative scope")
    reg.rotate(db, current, staff, _assignment_columns(db, body.assignment), body.effective_date, body.reason)
    db.commit()
    return get_staff(staff_id, db, current)


@router.post("/{staff_id}/exit")
def exit_staff(staff_id: int, body: ExitIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*ADMINS))):
    staff = _get(db, current, staff_id)
    _check_admin_for_staff(db, current, staff)
    if staff.status == "EXITED":
        raise HTTPException(status_code=409, detail="Already exited")
    reg.exit_staff(db, current, staff, body.end_date, body.reason)
    db.commit()
    return get_staff(staff_id, db, current)


@router.post("/{staff_id}/login", status_code=201)
def create_login(staff_id: int, body: LoginIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    """Give a staff member a provider account (system administrators manage accounts)."""
    staff = db.get(Staff, staff_id)
    if not staff:
        raise HTTPException(status_code=404, detail="Staff member not found")
    if staff.user_id:
        raise HTTPException(status_code=409, detail="This staff member already has a login")
    if username_taken(db, body.username):
        raise HTTPException(status_code=409, detail="Username or phone already used by another account")
    user = User(username=body.username.strip(), hashed_password=hash_password(body.temporary_password), full_name=staff.legal_name,
                phone=staff.verified_phone, must_change_password=True)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Username or phone already used by another account")
    db.add(UserRole(user_id=user.id, role_id=db.query(Role).filter(Role.name == PROVIDER).one().id, assigned_by=current.id))
    staff.user_id = user.id
    system_audit.record(db, current, "user", user.id, "create_for_staff", after={"staff_id": staff.id, "username": user.username, "roles": [PROVIDER]})
    db.commit()
    return {"user_id": user.id, "username": user.username}
