"""A CTC In-Charge who also provides services, recording their own timesheets.

Every facility timesheet is verified first by the facility's CTC In-Charge. When the in-charge is the provider, nobody
at the facility can verify it: a person never reviews their own work. So:
- a Technical Officer covering the in-charge's region and cadre gives them permission to record their own work;
- without it, the in-charge cannot start or submit a timesheet at the facility they verify;
- with it, their timesheet skips the CTC step and goes straight to Technical review, then RM and Regional Finance as
  for everyone else. The submission records which permission it used.
A provider who is a CTC In-Charge somewhere else is verified by that facility's in-charge as usual.
"""
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import exists
from sqlalchemy.orm import Session

from ..core.roles import SUPERVISOR
from ..models import Cadre, CtcOwnWorkPermission, Role, Staff, StaffAssignment, User, UserRole, UserScope

NO_PERMISSION = ("You are the CTC In-Charge of this facility, so you cannot verify your own timesheet. Ask your "
                 "Technical Officer to allow you to record your own work as {cadre}; your timesheet then goes "
                 "straight to Technical review.")


def is_facility_ctc(db: Session, staff: Staff, assignment: Optional[StaffAssignment]) -> bool:
    """Whether this provider is, by their own account, a CTC In-Charge of the facility their placement is at."""
    if not staff.user_id or assignment is None or assignment.facility_id is None:
        return False
    holds_role = exists().where(UserRole.user_id == staff.user_id, UserRole.role_id == Role.id, Role.name == SUPERVISOR)
    covers_facility = exists().where(UserScope.user_id == staff.user_id, UserScope.facility_id == assignment.facility_id)
    return db.query(holds_role & covers_facility).scalar()


def active_permission(db: Session, staff_id: int, cadre_id: int) -> Optional[CtcOwnWorkPermission]:
    return (db.query(CtcOwnWorkPermission)
            .filter(CtcOwnWorkPermission.staff_id == staff_id, CtcOwnWorkPermission.cadre_id == cadre_id,
                    CtcOwnWorkPermission.revoked_at.is_(None)).first())


def permission_for(db: Session, staff: Staff, assignment: Optional[StaffAssignment], cadre_id: int) -> Optional[CtcOwnWorkPermission]:
    """None when this person's timesheet follows the usual CTC step. The permission when they are their facility's
    CTC In-Charge and may record their own work. Refuses an in-charge who has no permission for this cadre."""
    if not is_facility_ctc(db, staff, assignment):
        return None
    permission = active_permission(db, staff.id, cadre_id)
    if permission is None:
        cadre = db.get(Cadre, cadre_id)
        raise HTTPException(403, NO_PERMISSION.format(cadre=cadre.name if cadre else "your cadre"))
    return permission


def output(db: Session, permission: Optional[CtcOwnWorkPermission]) -> Optional[dict]:
    """How a work log shows the skipped CTC step: who allowed it and when."""
    if permission is None:
        return None
    granter = db.get(User, permission.granted_by)
    return {"permission_id": permission.id, "granted_by_name": granter.full_name if granter else None,
            "granted_at": permission.created_at, "revoked_at": permission.revoked_at}


def for_log(db: Session, log) -> Optional[dict]:
    return output(db, db.get(CtcOwnWorkPermission, log.ctc_permission_id)) if log.ctc_permission_id else None
