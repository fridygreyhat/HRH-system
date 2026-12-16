"""Sick and maternity leave days on the Payroll timesheet

A leave day is a day on the timesheet with no hours worked, marked SICK or MATERNITY. The hours check now allows zero
hours on a leave day only.

Revision ID: e3c1a8f05b72
Revises: d9b2e6f40a17
"""
import sqlalchemy as sa
from alembic import op

revision = "e3c1a8f05b72"
down_revision = "d9b2e6f40a17"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("work_log_entries", sa.Column("leave_type", sa.String(20), nullable=True))
    op.drop_constraint(op.f("ck_work_log_entries_hours"), "work_log_entries", type_="check")
    op.create_check_constraint(
        "hours", "work_log_entries",
        "(hours_worked > 0 OR leave_type IS NOT NULL) AND hours_worked >= 0 AND hours_worked <= 24")
    op.create_check_constraint(
        "leave_type", "work_log_entries", "leave_type IS NULL OR leave_type IN ('SICK', 'MATERNITY')")


def downgrade():
    op.execute("DELETE FROM work_log_entries WHERE leave_type IS NOT NULL")
    op.drop_constraint(op.f("ck_work_log_entries_leave_type"), "work_log_entries", type_="check")
    op.drop_constraint(op.f("ck_work_log_entries_hours"), "work_log_entries", type_="check")
    op.create_check_constraint("hours", "work_log_entries", "hours_worked > 0 AND hours_worked <= 24")
    op.drop_column("work_log_entries", "leave_type")
