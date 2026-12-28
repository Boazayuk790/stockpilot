"""a second kind of alert: run_out_risk (decision 0012)

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"

# The name is kept from 0003. The rule is now one active alert per product and kind.
INDEX = "uq_alerts_one_active_per_product"
ACTIVE = "WHERE status IN ('open', 'acknowledged')"


def upgrade() -> None:
    op.execute("ALTER TABLE alerts ADD COLUMN kind text NOT NULL DEFAULT 'low_stock'")
    op.execute(
        "ALTER TABLE alerts ADD COLUMN incoming integer, "
        "ADD COLUMN daily_forecast double precision, ADD COLUMN lead_time_days integer"
    )
    op.execute("ALTER TABLE alerts ALTER COLUMN reorder_point DROP NOT NULL")
    op.execute(
        "ALTER TABLE alerts ADD CONSTRAINT ck_alerts_kind_fields CHECK ("
        "(kind = 'low_stock' AND reorder_point IS NOT NULL) OR "
        "(kind = 'run_out_risk' AND incoming IS NOT NULL "
        "AND daily_forecast IS NOT NULL AND lead_time_days IS NOT NULL))"
    )
    op.execute(f"DROP INDEX {INDEX}")
    op.execute(f"CREATE UNIQUE INDEX {INDEX} ON alerts (tenant_id, product_id, kind) {ACTIVE}")
    op.execute(
        "GRANT UPDATE (incoming, daily_forecast, lead_time_days) ON alerts TO stockpilot_app"
    )


def downgrade() -> None:
    # Run-out alerts cannot be represented without the kind, so they are deleted.
    op.execute("DELETE FROM alerts WHERE kind = 'run_out_risk'")
    op.execute(f"DROP INDEX {INDEX}")
    op.execute("ALTER TABLE alerts DROP CONSTRAINT ck_alerts_kind_fields")
    op.execute(
        "ALTER TABLE alerts DROP COLUMN kind, DROP COLUMN incoming, "
        "DROP COLUMN daily_forecast, DROP COLUMN lead_time_days"
    )
    op.execute("ALTER TABLE alerts ALTER COLUMN reorder_point SET NOT NULL")
    op.execute(f"CREATE UNIQUE INDEX {INDEX} ON alerts (tenant_id, product_id) {ACTIVE}")
