"""CTC In-Charge's own timesheets: Technical permission, CTC step skipped

A CTC In-Charge who also provides services cannot verify their own timesheet. A Technical Officer covering their
region and cadre gives them permission to record their own work; their timesheet then goes straight to Technical
review. work_logs.ctc_permission_id records which permission a submission used.

Revision ID: a8d3e6f19c42
Revises: f7a2c5e81d34
"""
import sqlalchemy as sa
from alembic import op

revision = "a8d3e6f19c42"
down_revision = "f7a2c5e81d34"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ctc_own_work_permissions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("staff_id", sa.Integer(), sa.ForeignKey("staff.id"), nullable=False),
        sa.Column("cadre_id", sa.Integer(), sa.ForeignKey("cadres.id"), nullable=False),
        sa.Column("region_id", sa.Integer(), sa.ForeignKey("regions.id"), nullable=False),
        sa.Column("granted_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_by", sa.Integer(), sa.ForeignKey("users.id")),
    )
    op.create_index("ix_ctc_own_work_permissions_staff_id", "ctc_own_work_permissions", ["staff_id"])
    op.create_index("uq_ctc_own_work_active", "ctc_own_work_permissions", ["staff_id", "cadre_id"], unique=True,
                    postgresql_where=sa.text("revoked_at IS NULL"))
    op.add_column("work_logs", sa.Column("ctc_permission_id", sa.Integer(),
                                         sa.ForeignKey("ctc_own_work_permissions.id"), nullable=True))


def downgrade():
    op.drop_column("work_logs", "ctc_permission_id")
    op.drop_index("uq_ctc_own_work_active", table_name="ctc_own_work_permissions")
    op.drop_index("ix_ctc_own_work_permissions_staff_id", table_name="ctc_own_work_permissions")
    op.drop_table("ctc_own_work_permissions")
