"""Technical Officers allow a CTC In-Charge who also provides services to record their own timesheets.

Only the in-charges whose placement is in the officer's technical area (region and cadre) are listed, and only those
can be given or lose permission. See backend/services/ctc_own_work.py for what the permission changes.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ...core import audit as system_audit
from ...core.roles import SUPERVISOR, TECHNICAL_OFFICER
from ...core.security import CurrentUser, require_roles
from ...core.timeutil import local_today
from ...db.session import get_db
from ...models import (Cadre, CtcOwnWorkPermission, Facility, Region, Role, Staff, StaffAssignment, User, UserRole,
                       UserScope, utcnow)
from ...services.ctc_own_work import active_permission
from ...services.scope import assignments_in_role_scope
from ...services.v22_scope import may_manage

router = APIRouter()
technical = require_roles(TECHNICAL_OFFICER)


class GrantIn(BaseModel):
    staff_id: int = Field(gt=0)
    reason: str = Field(min_length=5, max_length=1000)


def in_charges(db: Session, current: CurrentUser):
    """(staff, current placement) for each active CTC In-Charge with a staff record whose placement, at a facility they
    verify, is in this officer's technical area."""
    scoped = assignments_in_role_scope(current, TECHNICAL_OFFICER)
    if scoped is None:
        return []
    today = local_today()
    supervisors = (db.query(UserScope.user_id, UserScope.facility_id)
                   .join(UserRole, UserRole.user_id == UserScope.user_id).join(Role, Role.id == UserRole.role_id)
                   .filter(Role.name == SUPERVISOR, UserScope.facility_id.is_not(None)))
    verifies = {(user_id, facility_id) for user_id, facility_id in supervisors}
    if not verifies:
        return []
    rows = (db.query(Staff, StaffAssignment).join(StaffAssignment, StaffAssignment.staff_id == Staff.id)
            .join(User, User.id == Staff.user_id)
            .filter(Staff.status == "ACTIVE", User.is_active.is_(True), Staff.user_id != current.id,
                    Staff.user_id.in_({user_id for user_id, _ in verifies}),
                    StaffAssignment.id.in_(scoped), StaffAssignment.start_date <= today,
                    or_(StaffAssignment.end_date.is_(None), StaffAssignment.end_date >= today))
            .order_by(StaffAssignment.is_primary.desc(), StaffAssignment.start_date.desc()))
    found = {}
    for staff, assignment in rows:
        if (staff.user_id, assignment.facility_id) in verifies and staff.id not in found \
                and may_manage(current, assignment.region_id, staff.cadre_id, role=TECHNICAL_OFFICER):
            found[staff.id] = (staff, assignment)
    return list(found.values())


def output(db: Session, row: CtcOwnWorkPermission) -> dict:
    granter = db.get(User, row.granted_by)
    revoker = db.get(User, row.revoked_by) if row.revoked_by else None
    return {"id": row.id, "staff_id": row.staff_id, "cadre": db.get(Cadre, row.cadre_id).name,
            "region": db.get(Region, row.region_id).name, "reason": row.reason,
            "granted_by_name": granter.full_name if granter else None, "granted_at": row.created_at,
            "revoked_at": row.revoked_at, "revoked_by_name": revoker.full_name if revoker else None,
            "status": "REVOKED" if row.revoked_at else "ACTIVE"}


@router.get("")
def list_in_charges(db: Session = Depends(get_db), current: CurrentUser = Depends(technical)):
    """The CTC In-Charges in my technical area, with their permission (if any) and its history."""
    result = []
    for staff, assignment in in_charges(db, current):
        history = (db.query(CtcOwnWorkPermission).filter(CtcOwnWorkPermission.staff_id == staff.id)
                   .order_by(CtcOwnWorkPermission.created_at.desc()).all())
        active = next((row for row in history if row.revoked_at is None and row.cadre_id == staff.cadre_id), None)
        result.append({
            "staff_id": staff.id, "name": staff.legal_name, "cadre": db.get(Cadre, staff.cadre_id).name,
            "region": db.get(Region, assignment.region_id).name,
            "facility": db.get(Facility, assignment.facility_id).name if assignment.facility_id else None,
            "permission": output(db, active) if active else None,
            "history": [output(db, row) for row in history],
        })
    return sorted(result, key=lambda item: (item["region"], item["facility"] or "", item["name"]))


@router.post("", status_code=201)
def grant(body: GrantIn, db: Session = Depends(get_db), current: CurrentUser = Depends(technical)):
    reason = body.reason.strip()
    if len(reason) < 5:
        raise HTTPException(422, "Enter a meaningful reason for allowing this CTC In-Charge to record their own work.")
    match = next(((staff, assignment) for staff, assignment in in_charges(db, current) if staff.id == body.staff_id), None)
    if not match:
        raise HTTPException(403, "This person is not a CTC In-Charge in your technical area and cadre.")
    staff, assignment = match
    db.query(Staff).filter(Staff.id == staff.id).with_for_update().one()  # one grant at a time for this person
    if active_permission(db, staff.id, staff.cadre_id):
        raise HTTPException(409, "This CTC In-Charge already has permission to record their own work.")
    row = CtcOwnWorkPermission(staff_id=staff.id, cadre_id=staff.cadre_id, region_id=assignment.region_id,
                               granted_by=current.id, reason=reason)
    db.add(row)
    db.flush()
    system_audit.record(db, current, "ctc_own_work_permission", row.id, "grant",
                        after={"staff_id": staff.id, "cadre_id": staff.cadre_id, "region_id": assignment.region_id,
                               "reason": reason})
    db.commit()
    return output(db, row)


@router.delete("/{permission_id}")
def revoke(permission_id: int, db: Session = Depends(get_db), current: CurrentUser = Depends(technical)):
    """Revoking stops new submissions; timesheets already with Technical stay there."""
    row = db.get(CtcOwnWorkPermission, permission_id)
    if not row:
        raise HTTPException(404, "Permission not found")
    staff = db.get(Staff, row.staff_id)
    if staff.user_id == current.id or not may_manage(current, row.region_id, row.cadre_id, role=TECHNICAL_OFFICER):
        raise HTTPException(403, "This permission is not in your technical area and cadre.")
    db.query(Staff).filter(Staff.id == row.staff_id).with_for_update().one()
    if row.revoked_at is None:
        row.revoked_at, row.revoked_by = utcnow(), current.id
        system_audit.record(db, current, "ctc_own_work_permission", row.id, "revoke",
                            after={"staff_id": row.staff_id, "cadre_id": row.cadre_id})
        db.commit()
    return output(db, row)
