"""sales order cancellation: columns, state rules, double-compensation guard

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE sales_orders
          ADD COLUMN cancelled_at timestamptz,
          ADD COLUMN cancelled_by_user_id uuid,
          ADD COLUMN cancel_idempotency_key text,
          ADD CONSTRAINT fk_sales_orders_cancelled_by_user_id_users
            FOREIGN KEY (cancelled_by_user_id) REFERENCES users (id),
          ADD CONSTRAINT uq_sales_orders_tenant_id_cancel_idempotency_key
            UNIQUE (tenant_id, cancel_idempotency_key)
        """
    )

    # Orders cancelled before this migration have no cancellation time. Use the creation time,
    # the best value available. ALTER TABLE holds an exclusive lock until commit, so turning RLS
    # off for this one UPDATE is invisible to every other session. It also keeps the backfill
    # working when the migrating role is not a superuser (FORCE RLS applies to table owners).
    op.execute("ALTER TABLE sales_orders DISABLE ROW LEVEL SECURITY")
    op.execute("UPDATE sales_orders SET cancelled_at = created_at WHERE status = 'cancelled'")
    op.execute("ALTER TABLE sales_orders ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE sales_orders FORCE ROW LEVEL SECURITY")

    op.execute(
        "ALTER TABLE sales_orders DROP CONSTRAINT ck_sales_orders_confirmed_at_matches_status"
    )
    # CASE with ELSE false can never evaluate to NULL, and a NULL result would pass a CHECK.
    op.execute(
        """
        ALTER TABLE sales_orders ADD CONSTRAINT ck_sales_orders_state_timestamps CHECK (
          CASE status
            WHEN 'draft' THEN confirmed_at IS NULL AND cancelled_at IS NULL
            WHEN 'confirmed' THEN confirmed_at IS NOT NULL AND cancelled_at IS NULL
            WHEN 'cancelled' THEN cancelled_at IS NOT NULL
            ELSE false
          END)
        """
    )
    op.execute(
        """
        ALTER TABLE sales_orders ADD CONSTRAINT ck_sales_orders_cancel_fields CHECK (
          (cancel_idempotency_key IS NULL
             OR (status = 'cancelled' AND char_length(cancel_idempotency_key) BETWEEN 1 AND 128))
          AND (cancelled_by_user_id IS NULL OR status = 'cancelled'))
        """
    )

    # One compensating receipt per order line, whatever the application does.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_stock_movements_one_cancel_receipt_per_line
        ON stock_movements (tenant_id, source_id, product_id, location_id)
        WHERE source_type = 'sales_order' AND movement_type = 'receipt'
        """
    )

    op.execute(
        "GRANT UPDATE (cancelled_at, cancelled_by_user_id, cancel_idempotency_key) "
        "ON sales_orders TO stockpilot_app"
    )


def downgrade() -> None:
    # The old rule cannot represent a cancelled order that keeps its confirmation time.
    # Refuse rather than silently destroy that history.
    op.execute(
        """
        DO $$
        BEGIN
          IF EXISTS (SELECT 1 FROM sales_orders
                     WHERE status = 'cancelled' AND confirmed_at IS NOT NULL) THEN
            RAISE EXCEPTION 'cannot downgrade 0004: confirmed-then-cancelled orders exist';
          END IF;
        END $$;
        """
    )
    op.execute("DROP INDEX uq_stock_movements_one_cancel_receipt_per_line")
    op.execute(
        "ALTER TABLE sales_orders DROP CONSTRAINT ck_sales_orders_state_timestamps, "
        "DROP CONSTRAINT ck_sales_orders_cancel_fields"
    )
    op.execute(
        "ALTER TABLE sales_orders DROP COLUMN cancel_idempotency_key, "
        "DROP COLUMN cancelled_by_user_id, DROP COLUMN cancelled_at"
    )
    op.execute(
        "ALTER TABLE sales_orders ADD CONSTRAINT ck_sales_orders_confirmed_at_matches_status "
        "CHECK ((status = 'confirmed') = (confirmed_at IS NOT NULL))"
    )
