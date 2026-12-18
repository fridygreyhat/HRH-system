"""Configuration and administration. Every change is written to the append-only audit_events table."""
import logging
import secrets
from datetime import date
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, create_model, field_validator
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...core import audit as system_audit
from ...core.audit_access import AUDIT_ADMIN_ROLES
from ...core.roles import (
    ALL_ROLES,
    CENTRAL_ADMIN,
    CSO_FINANCE,
    FHI360_FINANCE,
    OVERSIGHT,
    CSO_TECHNICAL,
    FACILITY_IN_CHARGE,
    PROVIDER,
    REGIONAL_ADMIN,
    REGIONAL_FINANCE,
    ROLE_DESCRIPTIONS,
    RPM,
    SUPER_ADMIN,
    SUPERVISOR,
    SYSTEM_ADMIN,
    TECHNICAL_OFFICER,
)
from ...core.security import CurrentUser, get_current_user, get_user_roles, hash_password, load_current_user, require_roles
from ...core.phones import tz_mobile
from ...core.serialize import mask_phone, to_dict
from ...core.settings import DEFAULTS, SETTING_DESCRIPTIONS, all_settings
from ...db.session import get_db
from ...models import (
    AuditEvent,
    Cadre,
    CadreFormField,
    ClaimCategory,
    ClaimComponent,
    Cluster,
    CommunityArea,
    District,
    Facility,
    FundingSource,
    Organization,
    PaymentRoute,
    PayPeriod,
    RateRule,
    Region,
    Role,
    Section,
    SMSOutbox,
    SMSTemplate,
    Staff,
    SystemSetting,
    User,
    UserReviewCadre,
    UserRole,
    UserScope,
    Ward,
    utcnow,
)
from ...services import notifications
from ...services.forms import cadre_out
from ...services.rate_rules import USABLE_RATE_STATUSES, rate_rule_out
from ...services.templates import EVENTS, LANGUAGES, PROTECTED_EVENTS
from .staff import StaffCreate, new_staff_record

router = APIRouter()
logger = logging.getLogger(__name__)
AUTO_COLUMNS = {"id", "created_at", "updated_at"}


def _commit(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        logger.warning("Integrity error on save: %s", getattr(getattr(e.orig, "diag", None), "message_primary", None) or type(e.orig).__name__)
        raise HTTPException(status_code=409, detail="This conflicts with a record that already exists (for example the same name, number or code). Check the values and try again.")


def _schema(model) -> type[BaseModel]:
    fields: dict[str, Any] = {}
    for column in sa_inspect(model).columns:
        if column.key in AUTO_COLUMNS:
            continue
        py_type = column.type.python_type
        required = not column.nullable and column.default is None and not column.primary_key
        if column.primary_key:  # natural keys such as sections.code
            required = True
        fields[column.key] = (py_type, ...) if required else (Optional[py_type], None)
    return create_model(f"{model.__name__}In", **fields)


def _crud(path: str, model, write_roles: tuple[str, ...], order_by=None, pk="id", normalize=None) -> None:
    """List/create/update for configuration tables; any signed-in user reads, `write_roles` change.

    `normalize(item)` may tidy a submitted item before it is saved.
    """
    schema = _schema(model)
    order = order_by if order_by is not None else getattr(model, pk)

    @router.get(f"/{path}", name=f"list_{path}")
    def list_items(db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
        return [to_dict(row) for row in db.query(model).order_by(order).all()]

    @router.post(f"/{path}", status_code=201, name=f"create_{path}")
    def create_item(item: schema, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*write_roles))):  # type: ignore[valid-type]
        if normalize:
            normalize(item)
        row = model(**item.model_dump())
        db.add(row)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="Already exists or references unknown data")
        system_audit.record(db, current, path, getattr(row, pk), "create", after=item.model_dump())
        _commit(db)
        return to_dict(row)

    @router.put(f"/{path}/{{item_id}}", name=f"update_{path}")
    def update_item(item_id: str, item: schema, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*write_roles))):  # type: ignore[valid-type]
        if pk == "id" and not item_id.isdecimal():
            raise HTTPException(status_code=404, detail="Not found")
        row = db.get(model, int(item_id) if pk == "id" else item_id)
        if not row:
            raise HTTPException(status_code=404, detail="Not found")
        if normalize:
            normalize(item)
        before = to_dict(row)
        for key, value in item.model_dump().items():
            if key != pk:
                setattr(row, key, value)
        system_audit.record(db, current, path, item_id, "update", before=before, after=item.model_dump())
        _commit(db)
        return to_dict(row)


def _normalize_form_type(item) -> None:
    """Form types are matched exactly, so `salary` would quietly be treated as an unknown type."""
    item.form_type = (item.form_type or "").strip().upper() or None


_crud("organizations", Organization, (CENTRAL_ADMIN,), Organization.name)
_crud("regions", Region, (CENTRAL_ADMIN,), Region.name)
_crud("clusters", Cluster, (CENTRAL_ADMIN,), Cluster.name)
_crud("districts", District, (CENTRAL_ADMIN,), District.name)
_crud("wards", Ward, (CENTRAL_ADMIN,), Ward.name)
_crud("facilities", Facility, (CENTRAL_ADMIN,), Facility.name)


class FacilityNameIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=3, max_length=1000)


@router.patch("/facilities/{facility_id}/name")
def rename_facility(facility_id: int, body: FacilityNameIn, db: Session = Depends(get_db),
                    current: CurrentUser = Depends(require_roles(CENTRAL_ADMIN))):
    name = " ".join(body.name.split())
    if not name or len(body.reason.strip()) < 3:
        raise HTTPException(422, "Give the facility name and a reason for the correction.")
    facility = db.query(Facility).filter_by(id=facility_id).with_for_update().first()
    if not facility:
        raise HTTPException(404, "Facility not found")
    from sqlalchemy import func
    if db.query(Facility.id).filter(
        Facility.ward_id == facility.ward_id, Facility.id != facility.id, func.lower(Facility.name) == name.lower()
    ).first():
        raise HTTPException(409, "Another facility in this ward already has that name. Change the provider placement instead of renaming it.")
    before = {"name": facility.name}
    facility.name = name
    system_audit.record(db, current, "facilities", facility.id, "rename", before=before,
                        after={"name": name}, reason=body.reason.strip())
    _commit(db)
    return to_dict(facility)


_crud("community-areas", CommunityArea, (CENTRAL_ADMIN,), CommunityArea.name)
_crud("sections", Section, (CENTRAL_ADMIN,), Section.code, pk="code")
from .pay_periods import router as pay_periods_router
router.include_router(pay_periods_router)
_crud("funding-sources", FundingSource, (FHI360_FINANCE,), FundingSource.name)
_crud("claim-categories", ClaimCategory, (FHI360_FINANCE,), ClaimCategory.name, normalize=_normalize_form_type)


@router.get("/payment-routes")
def payment_routes(db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    return [to_dict(r) for r in db.query(PaymentRoute).order_by(PaymentRoute.code)]


@router.get("/roles")
def roles(_: CurrentUser = Depends(get_current_user)):
    return [{"name": name, "description": desc} for name, desc in ROLE_DESCRIPTIONS.items()]


# --- Cadre form templates ------------------------------------------------------------------


@router.get("/cadres")
def cadres(db: Session = Depends(get_db), current: CurrentUser = Depends(get_current_user)):
    """Admins also see inactive fields so they can be reviewed and re-enabled."""
    return [cadre_out(db, c, include_inactive=CENTRAL_ADMIN in current.roles) for c in db.query(Cadre).order_by(Cadre.id)]


class CadreUpdate(BaseModel):
    name: str
    form_title: Optional[str] = None
    uses_facility_geofence: bool
    requires_facility_endorsement: bool
    technical_reviewer_title: Optional[str] = Field(default=None, max_length=255)
    uses_section: bool
    occupation_options: List[str] = []
    is_active: bool = True


@router.put("/cadres/{cadre_id}")
def update_cadre(cadre_id: int, body: CadreUpdate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CENTRAL_ADMIN))):
    cadre = db.get(Cadre, cadre_id)
    if not cadre:
        raise HTTPException(status_code=404, detail="Cadre not found")
    before = to_dict(cadre)
    for key, value in body.model_dump().items():
        setattr(cadre, key, value)
    system_audit.record(db, current, "cadre", cadre.id, "update", before=before, after=body.model_dump())
    _commit(db)
    return cadre_out(db, cadre)


class FieldIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    label_en: str = Field(min_length=1, max_length=255)
    label_sw: Optional[str] = Field(default=None, max_length=255)
    field_type: str = Field(default="INTEGER", pattern="^(INTEGER|BOOLEAN)$")
    sort_order: int = 0
    is_active: bool = True


@router.post("/cadres/{cadre_id}/fields", status_code=201)
def add_field(cadre_id: int, body: FieldIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CENTRAL_ADMIN))):
    if not db.get(Cadre, cadre_id):
        raise HTTPException(status_code=404, detail="Cadre not found")
    row = CadreFormField(cadre_id=cadre_id, **body.model_dump())
    db.add(row)
    system_audit.record(db, current, "cadre_form_field", f"{cadre_id}:{body.key}", "create", after=body.model_dump())
    _commit(db)
    return to_dict(row)


@router.put("/cadres/{cadre_id}/fields/{key}")
def update_field(cadre_id: int, key: str, body: FieldIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(CENTRAL_ADMIN))):
    """Labels, order and visibility may change; the key and type are fixed once data exists."""
    row = db.query(CadreFormField).filter(CadreFormField.cadre_id == cadre_id, CadreFormField.key == key).first()
    if not row:
        raise HTTPException(status_code=404, detail="Field not found")
    if body.key != key or body.field_type != row.field_type:
        raise HTTPException(status_code=422, detail="A field's key and type cannot change; add a new field and deactivate this one")
    before = to_dict(row)
    row.label_en, row.label_sw, row.sort_order, row.is_active = body.label_en, body.label_sw, body.sort_order, body.is_active
    system_audit.record(db, current, "cadre_form_field", f"{cadre_id}:{key}", "update", before=before, after=body.model_dump())
    _commit(db)
    return to_dict(row)


# --- Rate rules (saved rates are active without a separate approval) ----------------------


class RateRuleIn(BaseModel):
    category_id: int
    cadre_id: Optional[int] = None
    region_id: Optional[int] = None
    component_name: str = Field(min_length=1, max_length=255)
    unit_type: str = Field(pattern="^(PER_DAY|PER_HOUR|PER_UNIT|FIXED)$")
    measure_key: Optional[str] = None
    rate_value: float = Field(ge=0, allow_inf_nan=False)
    currency: str = "TZS"
    cap_amount: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    effective_start_date: date
    effective_end_date: Optional[date] = None


@router.get("/rate-rules")
def rate_rules(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(FHI360_FINANCE, CSO_FINANCE, RPM, OVERSIGHT))):
    names = {u.id: u.full_name for u in db.query(User)}
    rows = db.query(RateRule).order_by(RateRule.category_id, RateRule.component_name, RateRule.effective_start_date.desc())
    return [{**rate_rule_out(r), "created_by_name": names.get(r.created_by)} for r in rows]


@router.post("/rate-rules", status_code=201)
def save_rate_rule(body: RateRuleIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(FHI360_FINANCE, CSO_FINANCE))):
    validate_rate_rule(db, body)
    rule = RateRule(**body.model_dump(), status="ACTIVE", created_by=current.id)
    db.add(rule)
    db.flush()
    system_audit.record(db, current, "rate_rule", rule.id, "create", after=body.model_dump())
    _commit(db)
    return to_dict(rule)


def validate_rate_rule(db: Session, body: RateRuleIn) -> None:
    for model, value, label in (
        (ClaimCategory, body.category_id, "Claim category"),
        (Cadre, body.cadre_id, "Cadre"),
        (Region, body.region_id, "Region"),
    ):
        if value is not None and db.get(model, value) is None:
            raise HTTPException(status_code=422, detail=f"{label} does not exist")
    if body.unit_type == "PER_UNIT" and not body.measure_key:
        raise HTTPException(status_code=422, detail="PER_UNIT rules must name the work-log measure they count")
    if body.measure_key:
        query = db.query(CadreFormField.key)
        if body.cadre_id:
            query = query.filter(CadreFormField.cadre_id == body.cadre_id)
        if body.measure_key not in {k for (k,) in query}:
            where = "that cadre's form" if body.cadre_id else "any cadre form"
            raise HTTPException(status_code=422, detail=f"'{body.measure_key}' is not a field on {where}")
    if body.effective_end_date and body.effective_end_date < body.effective_start_date:
        raise HTTPException(status_code=422, detail="End date is before start date")


@router.put("/rate-rules/{rule_id}")
def edit_rate_rule(rule_id: int, body: RateRuleIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(FHI360_FINANCE, CSO_FINANCE))):
    rule = db.query(RateRule).filter(RateRule.id == rule_id).with_for_update().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rate rule not found")
    if rule.status not in USABLE_RATE_STATUSES:
        raise HTTPException(status_code=409, detail="Only active rates can be edited. Create a new rate to replace an inactive rate.")
    validate_rate_rule(db, body)
    before = to_dict(rule)
    if db.query(ClaimComponent.id).filter(ClaimComponent.rate_rule_id == rule.id).first():
        # Preserve the source used by existing claim calculations.
        rule.status = "RETIRED"
        rule = RateRule(**body.model_dump(), status="ACTIVE", created_by=current.id)
        db.add(rule)
        db.flush()
    else:
        for key, value in body.model_dump().items():
            setattr(rule, key, value)
        rule.status = "ACTIVE"
    system_audit.record(db, current, "rate_rule", rule.id, "edit", before=before, after=to_dict(rule))
    _commit(db)
    return to_dict(rule)


@router.delete("/rate-rules/{rule_id}")
def delete_rate_rule(rule_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(FHI360_FINANCE, CSO_FINANCE))):
    rule = db.query(RateRule).filter(RateRule.id == rule_id).with_for_update().first()
    if not rule:
        raise HTTPException(status_code=404, detail="Rate rule not found")
    before = to_dict(rule)
    retained = db.query(ClaimComponent.id).filter(ClaimComponent.rate_rule_id == rule.id).first() is not None
    if retained:
        rule.status = "RETIRED"
    else:
        db.delete(rule)
    system_audit.record(db, current, "rate_rule", rule_id, "delete", before=before, after={"retained_for_history": retained})
    _commit(db)
    return {"id": rule_id, "retained_for_history": retained,
            "message": "Rate removed from use; its historical claim reference is preserved." if retained else "Rate deleted."}


class RetireIn(BaseModel):
    effective_end_date: date
    reason: str = Field(min_length=3)


@router.post("/rate-rules/{rule_id}/retire")
def retire_rate_rule(rule_id: int, body: RetireIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(FHI360_FINANCE, CSO_FINANCE))):
    """End-date an active rule. Past claims keep their authorized calculation snapshot."""
    rule = db.query(RateRule).filter(RateRule.id == rule_id).with_for_update().first()
    if not rule or rule.status not in USABLE_RATE_STATUSES:
        raise HTTPException(status_code=409, detail="Only active rules can be retired")
    if body.effective_end_date < rule.effective_start_date:
        raise HTTPException(status_code=422, detail="End date is before the rule's start")
    before = to_dict(rule)
    rule.effective_end_date = body.effective_end_date
    system_audit.record(db, current, "rate_rule", rule.id, "retire", before=before, after={"effective_end_date": body.effective_end_date}, reason=body.reason)
    _commit(db)
    return to_dict(rule)


# --- Users, roles and scopes ----------------------------------------------------------------


class ScopeIn(BaseModel):
    region_id: Optional[int] = None
    cluster_id: Optional[int] = None
    facility_id: Optional[int] = None
    community_area_id: Optional[int] = None
    organization_id: Optional[int] = None


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=100)
    password: str = Field(min_length=8, max_length=72)
    full_name: str = Field(min_length=1, max_length=255)
    phone: str = Field(min_length=9, max_length=20)

    @field_validator("phone")
    @classmethod
    def active_mobile(cls, value):
        return tz_mobile(value)
    email: Optional[str] = None
    preferred_language: str = Field(default="sw", pattern="^(en|sw)$")
    roles: List[str] = Field(min_length=1)
    scopes: List[ScopeIn] = []
    review_cadre_ids: List[int] = []  # technical area, for technical officers
    # A health worker (CHW, Data Clerk, HCP) is linked to a staff record: an existing one, or a new one created here.
    staff_id: Optional[int] = None
    staff: Optional[StaffCreate] = None


class StaffLinkIn(BaseModel):
    staff_id: Optional[int] = None
    staff: Optional[StaffCreate] = None


class RolesIn(BaseModel):
    roles: List[str] = Field(min_length=1)
    reason: str = Field(min_length=3)


class ScopesIn(BaseModel):
    scopes: List[ScopeIn]
    reason: str = Field(min_length=3)


class ReviewCadresIn(BaseModel):
    cadre_ids: List[int]
    reason: str = Field(min_length=3)


class PasswordReset(BaseModel):
    new_password: str = Field(min_length=8, max_length=72)


class BulkPasswordReset(BaseModel):  # each account gets its own random password; none is typed in
    confirmation: str = Field(pattern=r"^RESET NON-SUPER-ADMIN PASSWORDS$")
    expected_count: int = Field(ge=0)
    reason: str = Field(min_length=10, max_length=500)


@router.post("/user-password-reset")
def reset_non_super_admin_passwords(body: BulkPasswordReset, db: Session = Depends(get_db),
                                    current: CurrentUser = Depends(require_roles(SUPER_ADMIN))):
    users = db.query(User).order_by(User.id).with_for_update().all()
    protected = {uid for (uid,) in db.query(UserRole.user_id).join(Role, Role.id == UserRole.role_id)
                 .filter(Role.name == SUPER_ADMIN)}
    targets = [user for user in users if user.id not in protected]
    if len(targets) != body.expected_count:
        raise HTTPException(status_code=409, detail="The account list changed. Refresh Users and review the reset again.")
    issued = []
    for user in targets:
        temporary = _temporary_password()
        issued.append({"username": user.username, "full_name": user.full_name, "phone": user.phone, "temporary_password": temporary})
        user.hashed_password = hash_password(temporary)
        user.must_change_password = True
        user.password_changed_at = utcnow()
        user.failed_login_count, user.locked_until = 0, None
        # Keep deactivated accounts deactivated. Never include credentials in audit data.
        system_audit.record(db, current, "user", user.id, "reset_password",
                            after={"bulk": True}, reason=body.reason)
    system_audit.record(db, current, "user", None, "bulk_password_reset",
                        after={"reset_count": len(targets), "super_admins_unchanged": len(protected)}, reason=body.reason)
    _commit(db)
    # Shown once and never stored: hand each person their own password privately.
    return {"reset_count": len(targets), "super_admins_unchanged": len(protected), "passwords": issued}


def _temporary_password() -> str:
    """12 characters from an alphabet without look-alikes (no 0/O, 1/l/I), easy to read out and type."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(12))


@router.get("/login-failures")
def login_failures(username: Optional[str] = None, limit: int = Query(100, ge=1, le=1000), db: Session = Depends(get_db),
                   _: CurrentUser = Depends(require_roles(SUPER_ADMIN))):
    query = db.query(AuditEvent).filter(AuditEvent.entity_type == "auth",
                                       AuditEvent.action.in_(("login_failed", "login_blocked")))
    if username and username.strip():
        query = query.filter(AuditEvent.after["username"].astext == username.strip())
    messages = {
        "unknown_user": "Username not found. Check the spelling or register the account.",
        "bad_password": "Incorrect password. Reset the password if needed.",
        "inactive": "Account is deactivated. Review the account before reactivating it.",
        "locked": "Account temporarily locked after repeated failed sign-ins. Reset the password or unlock it.",
    }
    rows = query.order_by(AuditEvent.id.desc()).limit(max(1, min(limit, 500))).all()
    names = {(row.after or {}).get("username", "") for row in rows}
    accounts = {user.username: user for user in db.query(User).filter(User.username.in_(names))} if names else {}
    pending = _recent_failures(db, list(accounts))
    now = utcnow()

    def account(name):
        user = accounts.get(name)
        if not user:
            return {"user_id": None}
        locked = bool(user.locked_until and user.locked_until > now)
        return {"user_id": user.id, "full_name": user.full_name, "is_active": user.is_active, "is_locked": locked,
                "failed_signins": pending.get(name, 0), "blocked": locked or pending.get(name, 0) > 0}
    return [{
        **account((row.after or {}).get("username", "")),
        "id": row.id, "created_at": row.created_at, "username": (row.after or {}).get("username", ""),
        "reason": "locked" if row.action == "login_blocked" or (row.after or {}).get("locked")
                  else (row.after or {}).get("reason", "unknown"),
        "message": messages.get(
            "locked" if row.action == "login_blocked" or (row.after or {}).get("locked")
            else (row.after or {}).get("reason"), "Sign-in failed. Review this account."),
    } for row in rows]


def _recent_failures(db: Session, usernames: list[str]) -> dict[str, int]:
    """Failed sign-ins inside the lockout window, per username (what can block a device or lock the account)."""
    from datetime import timedelta
    from sqlalchemy import func
    from ...core.settings import get_setting
    from ...models import LoginFailure
    if not usernames:
        return {}
    since = utcnow() - timedelta(minutes=get_setting(db, "login_lockout_minutes"))
    return dict(db.query(LoginFailure.username, func.count(LoginFailure.id))
                .filter(LoginFailure.username.in_(usernames), LoginFailure.failed_at > since)
                .group_by(LoginFailure.username).all())


def _users_out(db: Session, users: list[User]) -> list[dict]:
    """Four queries for the whole list, however many users there are."""
    ids = [user.id for user in users]
    roles, scopes, cadres = {}, {}, {}
    for user_id, role in db.query(UserRole.user_id, Role.name).join(Role, Role.id == UserRole.role_id).filter(UserRole.user_id.in_(ids)):
        roles.setdefault(user_id, []).append(role)
    for scope in db.query(UserScope).filter(UserScope.user_id.in_(ids)):
        scopes.setdefault(scope.user_id, []).append(to_dict(scope))
    for user_id, cadre_id in db.query(UserReviewCadre.user_id, UserReviewCadre.cadre_id).filter(UserReviewCadre.user_id.in_(ids)):
        cadres.setdefault(user_id, []).append(cadre_id)
    staff = dict(db.query(Staff.user_id, Staff.id).filter(Staff.user_id.in_(ids)).all())
    failures = _recent_failures(db, [user.username for user in users])
    from ...services.notifications import phone_checks as latest_sms
    phone_checks = latest_sms(db, [user.phone for user in users])
    return [{
        **to_dict(user, exclude=("hashed_password", "session_version")),
        "is_locked": bool(user.locked_until and user.locked_until > utcnow()),
        # Wrong passwords still counted against this username: enough from one phone or computer blocks it for a while.
        "failed_signins": failures.get(user.username, 0),
        "roles": sorted(roles.get(user.id, [])),  # as granted; a super admin's other roles are implied
        "scopes": scopes.get(user.id, []),
        "review_cadre_ids": sorted(cadres.get(user.id, [])),
        "staff_id": staff.get(user.id),
        "phone_check": phone_checks.get(user.phone),
    } for user in users]


def _user_out(db: Session, user: User) -> dict:
    return _users_out(db, [user])[0]


def _guard_super_admin(db: Session, current: CurrentUser, user: User) -> None:
    """Only a super administrator may change a super administrator's account."""
    if SUPER_ADMIN in get_user_roles(db, user.id) and not current.unrestricted:
        raise HTTPException(status_code=403, detail="Only a super administrator can change a super administrator's account")


# Roles that administer accounts or handle money. A system administrator alone could otherwise create a second account,
# give it these roles and approve their own payment-detail changes through it.
SUPER_ADMIN_GRANTS = {SYSTEM_ADMIN, CENTRAL_ADMIN, REGIONAL_ADMIN, REGIONAL_FINANCE, FHI360_FINANCE, CSO_FINANCE}


def _not_self(user: User, current: CurrentUser, what: str) -> None:
    if user.id == current.id:
        raise HTTPException(status_code=403, detail=f"You cannot change your own {what}; ask another administrator.")


def _set_roles(db: Session, user: User, roles: list[str], actor: CurrentUser) -> None:
    unknown = set(roles) - set(ALL_ROLES)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown roles {sorted(unknown)}")
    if SUPER_ADMIN in roles and not actor.unrestricted:
        raise HTTPException(status_code=403, detail="Only a super administrator can grant the super administrator role")
    added = set(roles) - set(get_user_roles(db, user.id))
    if added & SUPER_ADMIN_GRANTS and not actor.unrestricted:
        names = ", ".join(sorted(r.replace("_", " ").title() for r in added & SUPER_ADMIN_GRANTS))
        raise HTTPException(status_code=403, detail=f"Only a super administrator can grant {names}: these roles administer accounts or handle payments.")
    db.query(UserRole).filter(UserRole.user_id == user.id).delete()
    for role in db.query(Role).filter(Role.name.in_(roles)):
        db.add(UserRole(user_id=user.id, role_id=role.id, assigned_by=actor.id))


def _set_scopes(db: Session, user: User, scopes: list[ScopeIn], actor: CurrentUser) -> None:
    db.query(UserScope).filter(UserScope.user_id == user.id).delete()
    for s in scopes:
        if not any(s.model_dump().values()):
            raise HTTPException(status_code=422, detail="Each scope must name at least one region, cluster, facility, community area or organization")
        db.add(UserScope(user_id=user.id, created_by=actor.id, **s.model_dump()))


def _set_review_cadres(db: Session, user: User, cadre_ids: list[int], actor: CurrentUser) -> None:
    if set(cadre_ids) - {c.id for c in db.query(Cadre)}:
        raise HTTPException(status_code=422, detail="Unknown cadre in the technical area")
    db.query(UserReviewCadre).filter(UserReviewCadre.user_id == user.id).delete()
    for cadre_id in set(cadre_ids):
        db.add(UserReviewCadre(user_id=user.id, cadre_id=cadre_id, assigned_by=actor.id))


def _link_staff(db: Session, current: CurrentUser, user: User, staff_id: Optional[int], new_staff: Optional[StaffCreate]) -> Staff:
    """Link a login to its staff record and make sure it carries the provider role."""
    if bool(staff_id) == bool(new_staff):
        raise HTTPException(status_code=422, detail="Give either an existing staff record or the details of a new one")
    if db.query(Staff).filter(Staff.user_id == user.id).first():
        raise HTTPException(status_code=409, detail="This user is already linked to a staff record")
    if new_staff:
        staff = new_staff_record(db, current, new_staff)
    else:
        staff = db.query(Staff).filter(Staff.id == staff_id).with_for_update().first()
        if not staff or staff.user_id:
            raise HTTPException(status_code=409, detail="Staff record not found or already linked to a login")
    staff.user_id = user.id
    provider = db.query(Role).filter(Role.name == PROVIDER).one()
    if not db.query(UserRole).filter(UserRole.user_id == user.id, UserRole.role_id == provider.id).first():
        db.add(UserRole(user_id=user.id, role_id=provider.id, assigned_by=current.id))
    return staff


@router.get("/unlinked-staff")
def unlinked_staff(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    """Active staff records without a login, for linking from the Users screen."""
    rows = db.query(Staff).filter(Staff.user_id.is_(None), Staff.status == "ACTIVE").order_by(Staff.last_name, Staff.first_name).limit(1000)
    cadres = {c.id: c.code for c in db.query(Cadre)}
    return [{"id": s.id, "legal_name": s.legal_name, "cadre": cadres.get(s.cadre_id), "phone": s.verified_phone} for s in rows]


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    return _users_out(db, db.query(User).filter(User.deleted_at.is_(None)).order_by(User.username).all())


@router.post("/users", status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = User(username=body.username, hashed_password=hash_password(body.password), full_name=body.full_name, phone=body.phone,
                email=body.email, preferred_language=body.preferred_language, must_change_password=True)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Username or phone already in use")
    _check_role_setup(db, body)
    _set_roles(db, user, [r for r in body.roles if r != PROVIDER], current)
    _set_scopes(db, user, body.scopes, current)
    _set_review_cadres(db, user, body.review_cadre_ids, current)
    if body.staff_id or body.staff:
        _link_staff(db, current, user, body.staff_id, body.staff)
    elif PROVIDER in body.roles:
        raise HTTPException(status_code=422, detail="A provider account must be linked to a staff record (CHW, Data Clerk or HCP)")
    if not body.staff:  # a new staff record already sent its own welcome
        from ...services import notifications
        notifications.welcome(db, user, user.phone, user.full_name)
    system_audit.record(db, current, "user", user.id, "create", after=body.model_dump(exclude={"password": True, "staff": {"payment_account", "bank_account_number", "tin_number"}}, mode="json"))
    _commit(db)
    return _user_out(db, user)


ROLE_NAMES = {SUPERVISOR: "CTC In-Charge", FACILITY_IN_CHARGE: "Facility In-Charge", TECHNICAL_OFFICER: "FHI360 technical officer",
              CSO_TECHNICAL: "CSO technical officer", RPM: "Regional Manager", REGIONAL_FINANCE: "Regional Finance officer",
              CSO_FINANCE: "CSO Finance officer", REGIONAL_ADMIN: "regional administrator"}
# What each office role must be registered with, or its work never reaches it (see services/scope.py).
ROLE_NEEDS = {
    SUPERVISOR: ({"facility_id"}, False, "the facility (or facilities) where they verify work"),
    FACILITY_IN_CHARGE: ({"facility_id"}, False, "the facility (or facilities) they endorse"),
    TECHNICAL_OFFICER: ({"region_id", "cluster_id"}, True, "a region or cluster, and the cadres in their technical area"),
    CSO_TECHNICAL: (None, True, "their CSO, the regions they cover and the cadres they review"),
    RPM: ({"region_id"}, False, "the region (or regions) they authorize"),
    REGIONAL_FINANCE: ({"region_id"}, False, "the region (or regions) they cover"),
    CSO_FINANCE: ({"organization_id"}, False, "their CSO"),
    REGIONAL_ADMIN: ({"region_id"}, False, "the region (or regions) they administer"),
}


def _check_role_setup(db: Session, body) -> None:
    """A new account gets each role together with the places and cadres the role works on."""
    dims = {dim for scope in body.scopes for dim, value in scope.model_dump().items() if value is not None}
    for role in body.roles:
        if role not in ROLE_NEEDS:
            continue
        needs, cadres, what = ROLE_NEEDS[role]
        if role == CSO_TECHNICAL:
            ok = {"organization_id", "region_id"} <= dims
        else:
            ok = bool(needs & dims)
        if not ok or (cadres and not body.review_cadre_ids):
            raise HTTPException(status_code=422, detail=f"Register the {ROLE_NAMES[role]} with {what}.")


@router.post("/users/{user_id}/staff")
def link_staff(user_id: int, body: StaffLinkIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    """Link an existing login to a staff record, or register the staff record for it."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    if user.id == current.id:
        raise HTTPException(status_code=403, detail="You cannot link your own account to a staff record; ask another administrator.")
    staff = _link_staff(db, current, user, body.staff_id, body.staff)
    system_audit.record(db, current, "user", user.id, "link_staff", after={"staff_id": staff.id})
    _commit(db)
    return _user_out(db, user)


@router.put("/users/{user_id}/roles")
def set_roles(user_id: int, body: RolesIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    _not_self(user, current, "roles")
    before = sorted(get_user_roles(db, user.id))
    _set_roles(db, user, body.roles, current)
    system_audit.record(db, current, "user_roles", user.id, "set", before={"roles": before}, after={"roles": body.roles}, reason=body.reason)
    _commit(db)
    return _user_out(db, user)


@router.put("/users/{user_id}/scopes")
def set_scopes(user_id: int, body: ScopesIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    _not_self(user, current, "regions, facilities or organizations")
    before = [to_dict(s) for s in load_current_user(db, user).scopes]
    _set_scopes(db, user, body.scopes, current)
    system_audit.record(db, current, "user_scopes", user.id, "set", before={"scopes": before}, after={"scopes": [s.model_dump() for s in body.scopes]}, reason=body.reason)
    _commit(db)
    return _user_out(db, user)


@router.put("/users/{user_id}/review-cadres")
def set_review_cadres(user_id: int, body: ReviewCadresIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    """A technical officer's technical area: which cadres' work logs reach them for technical review."""
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    _not_self(user, current, "technical area")
    before = sorted(load_current_user(db, user).review_cadres)
    _set_review_cadres(db, user, body.cadre_ids, current)
    system_audit.record(db, current, "user_review_cadres", user.id, "set", before={"cadre_ids": before}, after={"cadre_ids": sorted(set(body.cadre_ids))}, reason=body.reason)
    _commit(db)
    return _user_out(db, user)


@router.post("/users/{user_id}/deactivate")
def deactivate(user_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    if user.id == current.id:
        raise HTTPException(status_code=422, detail="You cannot deactivate yourself")
    user.is_active = False
    system_audit.record(db, current, "user", user.id, "deactivate")
    _commit(db)
    return _user_out(db, user)


# Rows that belong to the account itself and go with it. Anything else naming the user is history (approvals,
# payments, sign-offs, the audit log): then the account is removed from use but its row stays, so history keeps its name.
OWN_ROWS = {("user_roles", "user_id"), ("user_scopes", "user_id"), ("user_review_cadres", "user_id"),
            ("sms_outbox", "user_id"), ("staff", "user_id"), ("users", "deleted_by")}


def _history(db: Session, user_id: int) -> list[str]:
    """Where the account appears in the system's records, other than its own roles, regions and messages."""
    from sqlalchemy import select
    from ...models import Base
    found = []
    for table in Base.metadata.sorted_tables:
        for column in table.columns:
            if any(fk.column.table.name == "users" for fk in column.foreign_keys) and (table.name, column.name) not in OWN_ROWS:
                if db.execute(select(column).where(column == user_id).limit(1)).first():
                    found.append(f"{table.name}.{column.name}")
    return found


class DeleteUserIn(BaseModel):
    confirmation: str = Field(min_length=1, max_length=120)
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/users/{user_id}/delete")
def delete_user(user_id: int, body: DeleteUserIn, db: Session = Depends(get_db),
                current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    """Delete an account. One never used is removed completely. One with history is removed from use: it leaves the
    user list, loses its roles, regions and password, frees its username and phone, and ends every session, while
    approvals and the audit trail keep naming who did what."""
    user = db.query(User).filter_by(id=user_id).with_for_update().first()
    if not user or user.deleted_at:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    if user.id == current.id:
        raise HTTPException(status_code=422, detail="You cannot delete your own account")
    if body.confirmation.strip() != user.username:
        raise HTTPException(status_code=422, detail=f"Type the username {user.username} to confirm")
    if SUPER_ADMIN in get_user_roles(db, user.id):
        others = (db.query(UserRole.user_id).join(Role, Role.id == UserRole.role_id).join(User, User.id == UserRole.user_id)
                  .filter(Role.name == SUPER_ADMIN, User.id != user.id, User.is_active.is_(True), User.deleted_at.is_(None)).count())
        if not others:
            raise HTTPException(status_code=422, detail="This is the last super administrator; add another one first")
    before = {**to_dict(user, exclude=("hashed_password", "session_version")), "roles": sorted(get_user_roles(db, user.id))}
    staff = db.query(Staff).filter_by(user_id=user.id).first()
    history = _history(db, user.id)
    db.query(UserRole).filter_by(user_id=user.id).delete()
    db.query(UserScope).filter_by(user_id=user.id).delete()
    db.query(UserReviewCadre).filter_by(user_id=user.id).delete()
    if staff:  # the staff record stays in the registry; a new account can be linked to it later
        staff.user_id = None
    if history:
        user.username = f"deleted-{user.id}-{user.username}"[:100]
        user.phone = f"deleted-{user.id}"[:20]
        user.email = None
        user.full_name = f"{user.full_name} (deleted)"[:255]
        user.hashed_password = hash_password(secrets.token_urlsafe(32))
        user.is_active = False
        user.session_version = (user.session_version or 0) + 1
        user.deleted_at, user.deleted_by = utcnow(), current.id
        outcome = "removed from use; its history is kept"
    else:
        from ...models import SMSOutbox
        db.query(SMSOutbox).filter_by(user_id=user.id).update({SMSOutbox.user_id: None})
        db.flush()
        db.delete(user)
        outcome = "deleted completely"
    system_audit.record(db, current, "user", user_id, "delete", before=before, reason=body.reason.strip(),
                        after={"outcome": outcome, "history": history[:20], "staff_unlinked": staff.id if staff else None})
    _commit(db)
    return {"deleted": True, "completely": not history, "outcome": outcome, "staff_id": staff.id if staff else None}


class UserUpdate(BaseModel):
    full_name: str = Field(min_length=1, max_length=255)
    phone: str = Field(min_length=9, max_length=20)

    @field_validator("phone")
    @classmethod
    def active_mobile(cls, value):
        return tz_mobile(value)
    email: Optional[str] = None
    preferred_language: str = Field(default="sw", pattern="^(en|sw)$")


@router.put("/users/{user_id}")
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    before = to_dict(user, exclude=("hashed_password", "session_version"))
    for key, value in body.model_dump().items():
        setattr(user, key, value)
    system_audit.record(db, current, "user", user.id, "update", before=before, after=body.model_dump())
    _commit(db)
    return _user_out(db, user)


@router.post("/users/{user_id}/reactivate")
def reactivate(user_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    user.is_active = True
    user.failed_login_count, user.locked_until = 0, None
    system_audit.record(db, current, "user", user.id, "reactivate")
    _commit(db)
    return _user_out(db, user)


@router.post("/users/{user_id}/reset-password", status_code=204)
def reset_password(user_id: int, body: PasswordReset, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    # Temporary password: the user must replace it, and every existing session ends.
    user.hashed_password = hash_password(body.new_password)
    user.must_change_password = True
    user.password_changed_at = utcnow()
    user.failed_login_count, user.locked_until = 0, None
    from ...models import LoginFailure
    db.query(LoginFailure).filter(LoginFailure.username == user.username).delete()  # every device may try again
    system_audit.record(db, current, "user", user.id, "reset_password")
    from ...services import notifications
    notifications.enqueue(db, "PASSWORD_RESET", user, None, name=(user.full_name or user.username).split(" ")[0])
    _commit(db)


@router.post("/users/{user_id}/unlock")
def unlock(user_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    _guard_super_admin(db, current, user)
    user.failed_login_count, user.locked_until = 0, None
    from ...models import LoginFailure
    db.query(LoginFailure).filter(LoginFailure.username == user.username).delete()  # every device may try again
    system_audit.record(db, current, "user", user.id, "unlock")
    _commit(db)
    return _user_out(db, user)


# --- Settings ------------------------------------------------------------------------------


@router.get("/settings")
def get_settings(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(SYSTEM_ADMIN, OVERSIGHT))):
    return [{"key": k, "value": v, "default": DEFAULTS[k], "description": SETTING_DESCRIPTIONS.get(k)} for k, v in all_settings(db).items()]


class SettingIn(BaseModel):
    value: Any
    reason: str = Field(min_length=3)


SETTING_LIMITS = {"login_max_failures": (3, 20), "login_lockout_minutes": (5, 1440), "reminder_after_hours": (1, 720),
                  "reminder_repeat_hours": (1, 720), "sms_max_attempts": (1, 20),
                  # Codes: long enough to guess only rarely, valid long enough to type, never unlimited tries.
                  "otp_length": (4, 8), "otp_ttl_minutes": (2, 60), "otp_max_attempts": (1, 10),
                  "otp_resend_cooldown_seconds": (10, 3600), "otp_max_sends_per_version": (1, 20),
                  "review_digest_hours": (1, 48), "sms_send_from_hour": (0, 23), "sms_send_until_hour": (1, 24),
                  "submit_reminder_hour": (0, 23), "backdate_grace_hours": (0, 1_000_000),
                  "hcp_government_daily_rate": (1, 10_000_000), "hcp_project_daily_rate": (1, 10_000_000)}
# Payment rules: a system administrator alone must not be able to drop proof of payment or bank-only payment.
SUPER_ADMIN_SETTINGS = {"payment_requires_proof", "bank_only_cadres", "hcp_government_daily_rate", "hcp_project_daily_rate"}


def _check_list_setting(db: Session, key: str, value) -> None:
    allowed = {
        "gps_capture_events": {"ENTRY", "SUBMIT"},
        "bank_only_cadres": {code for (code,) in db.query(Cadre.code)},
        "escalation_recipient_roles": set(ALL_ROLES),
    }.get(key)
    if key == "submit_reminder_days":
        if not all(isinstance(day, int) and not isinstance(day, bool) and 1 <= day <= 31 for day in value) or len(value) > 10:
            raise HTTPException(status_code=422, detail="submit_reminder_days: up to 10 days of the month, each from 1 to 31")
    elif allowed is not None and not (all(isinstance(item, str) for item in value) and set(value) <= allowed):
        raise HTTPException(status_code=422, detail=f"{key}: use only {', '.join(sorted(allowed))}")


@router.put("/settings/{key}")
def put_setting(key: str, body: SettingIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN))):
    if key not in DEFAULTS:
        raise HTTPException(status_code=404, detail="Unknown setting")
    if key in SUPER_ADMIN_SETTINGS and not current.unrestricted:
        raise HTTPException(status_code=403, detail="Only a super administrator can change payment rules.")
    if isinstance(DEFAULTS[key], list) and isinstance(body.value, list):
        _check_list_setting(db, key, body.value)
    if key in SETTING_LIMITS:
        low, high = SETTING_LIMITS[key]
        if isinstance(body.value, bool) or not isinstance(body.value, int) or not low <= body.value <= high:
            raise HTTPException(status_code=422, detail=f"{key} must be a whole number from {low} to {high}")
    if key in {"max_daily_hours", "max_weekly_hours", "saturday_min_hours", "saturday_max_hours", "services_max_daily_hours"}:
        if isinstance(body.value, bool) or not isinstance(body.value, (int, float)) or not 0 < body.value <= (120 if key == "max_weekly_hours" else 24):
            raise HTTPException(status_code=422, detail=f"{key} must be a number within its valid range")
        body.value = float(body.value)
        if key in {"saturday_min_hours", "saturday_max_hours"}:
            limits = all_settings(db)
            limits[key] = body.value
            if limits["saturday_min_hours"] > limits["saturday_max_hours"]:
                raise HTTPException(status_code=422, detail="Saturday minimum hours may not exceed Saturday maximum hours")
    elif type(body.value) is not type(DEFAULTS[key]):
        raise HTTPException(status_code=422, detail=f"{key} must be a {type(DEFAULTS[key]).__name__}")
    row = db.get(SystemSetting, key)
    before = row.value if row else DEFAULTS[key]
    if row:
        row.value, row.updated_by, row.updated_at = body.value, current.id, utcnow()
    else:
        db.add(SystemSetting(key=key, value=body.value, updated_by=current.id))
    system_audit.record(db, current, "setting", key, "update", before={"value": before}, after={"value": body.value}, reason=body.reason)
    _commit(db)
    return {"key": key, "value": body.value}


# --- SMS templates and outbox -------------------------------------------------------------

TEMPLATE_EDITORS = (RPM,)  # Oversight is read-only; it can still read the templates


@router.get("/sms-templates")
def sms_templates(db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(RPM, OVERSIGHT, SYSTEM_ADMIN))):
    out = []
    for event, meta in EVENTS.items():
        for lang in LANGUAGES:
            versions = db.query(SMSTemplate).filter(SMSTemplate.event_name == event, SMSTemplate.language == lang).order_by(SMSTemplate.version.desc()).all()
            active = next((v for v in versions if v.is_active), None)
            out.append({
                "event_name": event,
                "language": lang,
                "recipient": meta["recipient"],
                "variables": meta["variables"],
                "protected": event in PROTECTED_EVENTS,
                "active_text": None if event in PROTECTED_EVENTS else (active.template_text if active else meta[lang]),
                "active_version": active.version if active else None,
                "versions": [] if event in PROTECTED_EVENTS else [{"version": v.version, "text": v.template_text, "created_at": v.created_at, "is_active": v.is_active} for v in versions],
            })
    return out


class TemplateIn(BaseModel):
    event_name: str
    language: str = Field(pattern="^(en|sw)$")
    template_text: str = Field(min_length=5)


@router.post("/sms-templates/preview")
def preview_template(body: TemplateIn, _: CurrentUser = Depends(require_roles(*TEMPLATE_EDITORS, SYSTEM_ADMIN))):
    notifications.validate_template(body.event_name, body.template_text)
    sample = {"provider": "Asha Juma Mwakyusa", "period": "August 2026", "comment": "Please add evidence for 3 Aug", "hours": 48, "reference": "MP260901ABC", "minutes": 10}
    text = notifications.render(body.template_text, sample)
    return {"preview": text, "characters": len(text), "segments": (len(text) - 1) // 160 + 1}


@router.post("/sms-templates", status_code=201)
def publish_template(body: TemplateIn, db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(*TEMPLATE_EDITORS))):
    if body.event_name in PROTECTED_EVENTS:
        raise HTTPException(status_code=403, detail="The OTP message is protected and cannot be edited here")
    notifications.validate_template(body.event_name, body.template_text)
    query = db.query(SMSTemplate).filter(SMSTemplate.event_name == body.event_name, SMSTemplate.language == body.language)
    latest = query.order_by(SMSTemplate.version.desc()).with_for_update().first()
    query.update({SMSTemplate.is_active: False})
    row = SMSTemplate(event_name=body.event_name, language=body.language, version=(latest.version + 1) if latest else 1,
                      template_text=body.template_text, is_active=True, created_by=current.id)
    db.add(row)
    system_audit.record(db, current, "sms_template", f"{body.event_name}:{body.language}", "publish",
                        before={"text": latest.template_text if latest else None}, after={"text": body.template_text, "version": row.version})
    _commit(db)
    return to_dict(row)


@router.get("/sms-outbox")
def sms_outbox(status: Optional[str] = None, limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db), current: CurrentUser = Depends(require_roles(SYSTEM_ADMIN, OVERSIGHT))):
    query = db.query(SMSOutbox)
    if status:
        query = query.filter(SMSOutbox.status == status)
    rows = query.order_by(SMSOutbox.id.desc()).limit(min(limit, 1000)).all()
    full = SYSTEM_ADMIN in current.roles
    return [{**to_dict(r), "destination_phone": r.destination_phone if full else mask_phone(r.destination_phone)} for r in rows]


@router.get("/audit-events")
def audit_events(entity_type: Optional[str] = None, limit: int = Query(200, ge=1, le=1000), db: Session = Depends(get_db), _: CurrentUser = Depends(require_roles(*AUDIT_ADMIN_ROLES))):
    query = db.query(AuditEvent, User.full_name).outerjoin(User, User.id == AuditEvent.actor_id)
    if entity_type:
        query = query.filter(AuditEvent.entity_type == entity_type)
    return [{**to_dict(a), "actor_name": name} for a, name in query.order_by(AuditEvent.id.desc()).limit(min(limit, 1000))]
