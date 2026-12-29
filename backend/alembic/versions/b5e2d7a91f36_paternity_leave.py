"""Paternity leave days on the Payroll timesheet, beside sick and maternity leave

Revision ID: b5e2d7a91f36
Revises: a8d3e6f19c42
"""
from alembic import op

revision = "b5e2d7a91f36"
down_revision = "a8d3e6f19c42"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(op.f("ck_work_log_entries_leave_type"), "work_log_entries", type_="check")
    op.create_check_constraint(
        "leave_type", "work_log_entries", "leave_type IS NULL OR leave_type IN ('SICK', 'MATERNITY', 'PATERNITY')")


def downgrade():
    # A paternity day cannot stay once the type is gone: it becomes an empty day again, as if never recorded.
    op.execute("DELETE FROM work_log_entries WHERE leave_type = 'PATERNITY'")
    op.drop_constraint(op.f("ck_work_log_entries_leave_type"), "work_log_entries", type_="check")
    op.create_check_constraint(
        "leave_type", "work_log_entries", "leave_type IS NULL OR leave_type IN ('SICK', 'MATERNITY')")
