from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, text

from .base import Base, created_at


class CtcOwnWorkPermission(Base):
    """A Technical Officer lets a CTC In-Charge who also provides services record their own timesheets in one cadre.

    The in-charge cannot verify their own work, so with this permission their timesheet skips the CTC step and goes
    straight to Technical review. It lasts until revoked; revoked rows stay for the record.
    """
    __tablename__ = "ctc_own_work_permissions"
    __table_args__ = (
        # One active permission per person and cadre.
        Index("uq_ctc_own_work_active", "staff_id", "cadre_id", unique=True, postgresql_where=text("revoked_at IS NULL")),
    )
    id = Column(Integer, primary_key=True)
    staff_id = Column(Integer, ForeignKey("staff.id"), nullable=False, index=True)
    cadre_id = Column(Integer, ForeignKey("cadres.id"), nullable=False)
    region_id = Column(Integer, ForeignKey("regions.id"), nullable=False)
    granted_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    reason = Column(String(1000), nullable=False)
    created_at = created_at()
    revoked_at = Column(DateTime(timezone=True))
    revoked_by = Column(Integer, ForeignKey("users.id"))
