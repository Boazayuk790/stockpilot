"""orders, receipts, alerts, tenant currency

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"

SCOPED = (
    "sales_orders",
    "sales_order_items",
    "purchase_orders",
    "purchase_order_items",
    "purchase_receipts",
    "purchase_receipt_lines",
    "alerts",
)
CURRENCY_FORMAT = "currency ~ '^[A-Z]{3}$'"


def _id():
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _tenant():
    return sa.Column("tenant_id", sa.Uuid(), nullable=False)


def _created_at(name="created_at"):
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def _tenant_fk(table):
    return sa.ForeignKeyConstraint(
        ["tenant_id"], ["tenants.id"], name=f"fk_{table}_tenant_id_tenants"
    )


def _unique_id(table):
    return sa.UniqueConstraint("tenant_id", "id", name=f"uq_{table}_tenant_id_id")


def _same_tenant(table, column, parent):
    return sa.ForeignKeyConstraint(
        ["tenant_id", column],
        [f"{parent}.tenant_id", f"{parent}.id"],
        name=f"fk_{table}_{column}_same_tenant",
    )


def _user_fk(table, column):
    return sa.ForeignKeyConstraint([column], ["users.id"], name=f"fk_{table}_{column}_users")


def _money(name):
    return sa.Column(name, sa.BigInteger(), nullable=False)


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN currency text NOT NULL DEFAULT 'NGN'")
    op.execute(
        f"ALTER TABLE tenants ADD CONSTRAINT ck_tenants_currency_format CHECK ({CURRENCY_FORMAT})"
    )
    op.execute("GRANT UPDATE (currency) ON tenants TO stockpilot_app")

    op.execute("ALTER TABLE stock_movements ADD COLUMN source_type text, ADD COLUMN source_id uuid")
    op.execute(
        """
        ALTER TABLE stock_movements ADD CONSTRAINT ck_stock_movements_source_valid CHECK (
          (source_type IS NULL) = (source_id IS NULL)
          AND (source_type IS NULL OR source_type IN ('sales_order', 'purchase_receipt')))
        """
    )

    op.create_table(
        "sales_orders",
        _id(),
        _tenant(),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("customer_name", sa.Text(), nullable=True),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("confirm_idempotency_key", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by_user_id", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_sales_orders"),
        _tenant_fk("sales_orders"),
        _same_tenant("sales_orders", "location_id", "locations"),
        _user_fk("sales_orders", "created_by_user_id"),
        _user_fk("sales_orders", "confirmed_by_user_id"),
        _unique_id("sales_orders"),
        sa.UniqueConstraint(
            "tenant_id",
            "confirm_idempotency_key",
            name="uq_sales_orders_tenant_id_confirm_idempotency_key",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'confirmed', 'cancelled')",
            name=op.f("ck_sales_orders_status_valid"),
        ),
        sa.CheckConstraint(CURRENCY_FORMAT, name=op.f("ck_sales_orders_currency_format")),
        sa.CheckConstraint(
            "(status = 'confirmed') = (confirmed_at IS NOT NULL)",
            name=op.f("ck_sales_orders_confirmed_at_matches_status"),
        ),
        sa.CheckConstraint(
            "customer_name IS NULL OR char_length(customer_name) BETWEEN 1 AND 200",
            name=op.f("ck_sales_orders_customer_name_length"),
        ),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) BETWEEN 1 AND 500",
            name=op.f("ck_sales_orders_note_length"),
        ),
        sa.CheckConstraint(
            "confirm_idempotency_key IS NULL "
            "OR char_length(confirm_idempotency_key) BETWEEN 1 AND 128",
            name=op.f("ck_sales_orders_idempotency_key_length"),
        ),
    )
    op.create_index(
        "ix_sales_orders_tenant_id_created_at", "sales_orders", ["tenant_id", "created_at"]
    )

    op.create_table(
        "sales_order_items",
        _id(),
        _tenant(),
        sa.Column("sales_order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        _money("unit_price"),
        sa.Column(
            "line_total",
            sa.BigInteger(),
            sa.Computed("CAST(quantity AS bigint) * unit_price", persisted=True),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sales_order_items"),
        _tenant_fk("sales_order_items"),
        _same_tenant("sales_order_items", "sales_order_id", "sales_orders"),
        _same_tenant("sales_order_items", "product_id", "products"),
        sa.UniqueConstraint(
            "sales_order_id", "product_id", name="uq_sales_order_items_order_product"
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 1000000", name=op.f("ck_sales_order_items_quantity_valid")
        ),
        sa.CheckConstraint(
            "unit_price BETWEEN 0 AND 100000000000",
            name=op.f("ck_sales_order_items_unit_price_valid"),
        ),
    )

    op.create_table(
        "purchase_orders",
        _id(),
        _tenant(),
        sa.Column("supplier_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), server_default="draft", nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("expected_date", sa.Date(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_by_user_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.Column("ordered_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_orders"),
        _tenant_fk("purchase_orders"),
        _same_tenant("purchase_orders", "supplier_id", "suppliers"),
        _user_fk("purchase_orders", "created_by_user_id"),
        _unique_id("purchase_orders"),
        sa.CheckConstraint(
            "status IN ('draft', 'ordered', 'partially_received', 'received', 'cancelled')",
            name=op.f("ck_purchase_orders_status_valid"),
        ),
        sa.CheckConstraint(CURRENCY_FORMAT, name=op.f("ck_purchase_orders_currency_format")),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) BETWEEN 1 AND 500",
            name=op.f("ck_purchase_orders_note_length"),
        ),
    )
    op.create_index(
        "ix_purchase_orders_tenant_id_created_at", "purchase_orders", ["tenant_id", "created_at"]
    )

    op.create_table(
        "purchase_order_items",
        _id(),
        _tenant(),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        _money("unit_cost"),
        sa.Column("received_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "line_total",
            sa.BigInteger(),
            sa.Computed("CAST(quantity AS bigint) * unit_cost", persisted=True),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_order_items"),
        _tenant_fk("purchase_order_items"),
        _same_tenant("purchase_order_items", "purchase_order_id", "purchase_orders"),
        _same_tenant("purchase_order_items", "product_id", "products"),
        _unique_id("purchase_order_items"),
        sa.UniqueConstraint(
            "purchase_order_id", "product_id", name="uq_purchase_order_items_order_product"
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 1000000",
            name=op.f("ck_purchase_order_items_quantity_valid"),
        ),
        sa.CheckConstraint(
            "unit_cost BETWEEN 0 AND 100000000000",
            name=op.f("ck_purchase_order_items_unit_cost_valid"),
        ),
        sa.CheckConstraint(
            "received_quantity BETWEEN 0 AND quantity",
            name=op.f("ck_purchase_order_items_received_within_ordered"),
        ),
    )

    op.create_table(
        "purchase_receipts",
        _id(),
        _tenant(),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("received_by_user_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_receipts"),
        _tenant_fk("purchase_receipts"),
        _same_tenant("purchase_receipts", "purchase_order_id", "purchase_orders"),
        _same_tenant("purchase_receipts", "location_id", "locations"),
        _user_fk("purchase_receipts", "received_by_user_id"),
        _unique_id("purchase_receipts"),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_purchase_receipts_tenant_id_idempotency_key"
        ),
        sa.CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 128",
            name=op.f("ck_purchase_receipts_idempotency_key_length"),
        ),
    )

    op.create_table(
        "purchase_receipt_lines",
        _id(),
        _tenant(),
        sa.Column("receipt_id", sa.Uuid(), nullable=False),
        sa.Column("purchase_order_item_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_purchase_receipt_lines"),
        _tenant_fk("purchase_receipt_lines"),
        _same_tenant("purchase_receipt_lines", "receipt_id", "purchase_receipts"),
        _same_tenant("purchase_receipt_lines", "purchase_order_item_id", "purchase_order_items"),
        sa.UniqueConstraint(
            "receipt_id", "purchase_order_item_id", name="uq_purchase_receipt_lines_receipt_item"
        ),
        sa.CheckConstraint(
            "quantity BETWEEN 1 AND 1000000",
            name=op.f("ck_purchase_receipt_lines_quantity_valid"),
        ),
    )

    op.create_table(
        "alerts",
        _id(),
        _tenant(),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.Text(), server_default="open", nullable=False),
        sa.Column("on_hand", sa.Integer(), nullable=False),
        sa.Column("reorder_point", sa.Integer(), nullable=False),
        _created_at("opened_at"),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_alerts"),
        _tenant_fk("alerts"),
        _same_tenant("alerts", "product_id", "products"),
        _user_fk("alerts", "acknowledged_by_user_id"),
        sa.CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved')",
            name=op.f("ck_alerts_status_valid"),
        ),
    )
    op.create_index(
        "uq_alerts_one_active_per_product",
        "alerts",
        ["tenant_id", "product_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('open', 'acknowledged')"),
    )

    # Items can only change while the parent order is a draft. FOR SHARE makes a concurrent
    # confirm and an item insert serialize, so a confirmed order cannot gain an unfilled line.
    op.execute(
        """
        CREATE FUNCTION enforce_draft_parent() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE row_data jsonb; parent_id uuid; parent_status text;
        BEGIN
          IF TG_OP = 'DELETE' THEN
            row_data := to_jsonb(OLD);
          ELSE
            row_data := to_jsonb(NEW);
          END IF;
          parent_id := (row_data ->> TG_ARGV[1])::uuid;
          EXECUTE format('SELECT status FROM %I WHERE id = $1 FOR SHARE', TG_ARGV[0])
            INTO parent_status USING parent_id;
          IF parent_status IS DISTINCT FROM 'draft' THEN
            RAISE EXCEPTION 'order_not_draft'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'order_not_draft';
          END IF;
          IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
          RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER sales_order_items_draft_only BEFORE INSERT OR DELETE ON sales_order_items
        FOR EACH ROW EXECUTE FUNCTION enforce_draft_parent('sales_orders', 'sales_order_id')
        """
    )
    op.execute(
        """
        CREATE TRIGGER purchase_order_items_draft_only
        BEFORE INSERT OR DELETE ON purchase_order_items
        FOR EACH ROW EXECUTE FUNCTION enforce_draft_parent('purchase_orders', 'purchase_order_id')
        """
    )

    for table in SCOPED:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_tenant ON {table} FOR ALL TO stockpilot_app
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
            """
        )

    op.execute("GRANT SELECT, INSERT ON sales_orders TO stockpilot_app")
    op.execute(
        "GRANT UPDATE (status, customer_name, location_id, note, confirm_idempotency_key, "
        "confirmed_at, confirmed_by_user_id) ON sales_orders TO stockpilot_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON sales_order_items TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON purchase_orders TO stockpilot_app")
    op.execute(
        "GRANT UPDATE (status, supplier_id, expected_date, note, ordered_at) "
        "ON purchase_orders TO stockpilot_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON purchase_order_items TO stockpilot_app")
    op.execute("GRANT UPDATE (received_quantity) ON purchase_order_items TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON purchase_receipts TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON purchase_receipt_lines TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON alerts TO stockpilot_app")
    op.execute(
        "GRANT UPDATE (status, on_hand, acknowledged_at, acknowledged_by_user_id, resolved_at) "
        "ON alerts TO stockpilot_app"
    )


def downgrade() -> None:
    for table in (
        "alerts",
        "purchase_receipt_lines",
        "purchase_receipts",
        "purchase_order_items",
        "purchase_orders",
        "sales_order_items",
        "sales_orders",
    ):
        op.drop_table(table)
    op.execute("DROP FUNCTION enforce_draft_parent()")
    op.execute("ALTER TABLE stock_movements DROP COLUMN source_type, DROP COLUMN source_id")
    op.execute("ALTER TABLE tenants DROP COLUMN currency")
