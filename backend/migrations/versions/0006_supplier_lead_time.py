"""supplier lead time in days (optional, no default)

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.execute("ALTER TABLE suppliers ADD COLUMN lead_time_days integer")
    op.execute(
        "ALTER TABLE suppliers ADD CONSTRAINT ck_suppliers_lead_time_days_range "
        "CHECK (lead_time_days IS NULL OR lead_time_days BETWEEN 0 AND 365)"
    )
    # Column grants add up: the grant from 0002 stays as it is.
    op.execute("GRANT UPDATE (lead_time_days) ON suppliers TO stockpilot_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (lead_time_days) ON suppliers FROM stockpilot_app")
    op.execute("ALTER TABLE suppliers DROP CONSTRAINT ck_suppliers_lead_time_days_range")
    op.execute("ALTER TABLE suppliers DROP COLUMN lead_time_days")
