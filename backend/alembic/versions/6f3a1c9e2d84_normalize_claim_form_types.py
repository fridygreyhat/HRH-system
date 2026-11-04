"""normalize stored claim category form types

Form types are matched exactly, so a category saved as `salary` created no timesheet claims. New saves are
normalized by the API; this corrects rows saved before that.

Revision ID: 6f3a1c9e2d84
Revises: 2c6e8f4a7b15
Create Date: 2026-11-05 09:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = '6f3a1c9e2d84'
down_revision: Union[str, None] = '2c6e8f4a7b15'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE claim_categories SET form_type = NULLIF(upper(btrim(form_type)), '') WHERE form_type IS DISTINCT FROM NULLIF(upper(btrim(form_type)), '')")


def downgrade() -> None:
    pass  # the original spelling is not kept, and the normalized value works on the earlier schema too
