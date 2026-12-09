"""catalog, suppliers, locations, stock ledger

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"

SCOPED = ("categories", "suppliers", "locations", "products", "stock_movements")


def _id():
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _tenant():
    return sa.Column("tenant_id", sa.Uuid(), nullable=False)


def _created_at():
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _is_active():
    return sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False)


def _tenant_fk(table):
    return sa.ForeignKeyConstraint(
        ["tenant_id"], ["tenants.id"], name=f"fk_{table}_tenant_id_tenants"
    )


def upgrade() -> None:
    op.create_table(
        "categories",
        _id(),
        _tenant(),
        sa.Column("name", sa.Text(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_categories"),
        _tenant_fk("categories"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_categories_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_categories_tenant_id_name"),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120", name=op.f("ck_categories_name_length")
        ),
    )
    op.create_table(
        "suppliers",
        _id(),
        _tenant(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("contact_email", sa.Text(), nullable=True),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_suppliers"),
        _tenant_fk("suppliers"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_suppliers_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_suppliers_tenant_id_name"),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 200", name=op.f("ck_suppliers_name_length")
        ),
    )
    op.create_table(
        "locations",
        _id(),
        _tenant(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_locations"),
        _tenant_fk("locations"),
        sa.UniqueConstraint("tenant_id", "id", name="uq_locations_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "name", name="uq_locations_tenant_id_name"),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120", name=op.f("ck_locations_name_length")
        ),
    )
    op.create_index(
        "uq_locations_one_default_per_tenant",
        "locations",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "products",
        _id(),
        _tenant(),
        sa.Column("sku", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("supplier_id", sa.Uuid(), nullable=True),
        sa.Column("unit", sa.Text(), server_default="each", nullable=False),
        sa.Column("reorder_point", sa.Integer(), server_default="0", nullable=False),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_products"),
        _tenant_fk("products"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "category_id"],
            ["categories.tenant_id", "categories.id"],
            name="fk_products_category_same_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "supplier_id"],
            ["suppliers.tenant_id", "suppliers.id"],
            name="fk_products_supplier_same_tenant",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_products_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "sku", name="uq_products_tenant_id_sku"),
        sa.CheckConstraint(
            "char_length(sku) BETWEEN 1 AND 64", name=op.f("ck_products_sku_length")
        ),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 200", name=op.f("ck_products_name_length")
        ),
        sa.CheckConstraint("reorder_point >= 0", name=op.f("ck_products_reorder_point_valid")),
    )
    op.create_table(
        "stock_movements",
        _id(),
        _tenant(),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("movement_type", sa.Text(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("transfer_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=False),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_stock_movements"),
        _tenant_fk("stock_movements"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "product_id"],
            ["products.tenant_id", "products.id"],
            name="fk_stock_movements_product_same_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "location_id"],
            ["locations.tenant_id", "locations.id"],
            name="fk_stock_movements_location_same_tenant",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name="fk_stock_movements_actor_user_id_users"
        ),
        sa.UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_stock_movements_tenant_id_idempotency_key"
        ),
        sa.CheckConstraint(
            "movement_type IN ('receipt', 'sale', 'adjustment', 'transfer_out', 'transfer_in')",
            name=op.f("ck_stock_movements_type_valid"),
        ),
        sa.CheckConstraint(
            "(movement_type IN ('receipt', 'transfer_in') AND quantity > 0) "
            "OR (movement_type IN ('sale', 'transfer_out') AND quantity < 0) "
            "OR (movement_type = 'adjustment' AND quantity <> 0)",
            name=op.f("ck_stock_movements_quantity_sign"),
        ),
        sa.CheckConstraint(
            "idempotency_key IS NULL OR char_length(idempotency_key) BETWEEN 1 AND 128",
            name=op.f("ck_stock_movements_idempotency_key_length"),
        ),
    )
    op.create_index(
        "ix_stock_movements_balance",
        "stock_movements",
        ["tenant_id", "product_id", "location_id"],
    )

    # Existing tenants get a default location. Done before RLS is enabled, so it also
    # works when the migrating role is a non-superuser table owner.
    op.execute(
        "INSERT INTO locations (tenant_id, name, is_default) SELECT id, 'Main', true FROM tenants"
    )

    # Stock can never go negative. The advisory lock serializes deductions per
    # (tenant, product, location); the SUM runs after the lock, so it sees every
    # committed deduction. Positive movements cannot cause a negative balance.
    op.execute(
        """
        CREATE FUNCTION enforce_non_negative_stock() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE balance bigint;
        BEGIN
          IF NEW.quantity >= 0 THEN
            RETURN NEW;
          END IF;
          PERFORM pg_advisory_xact_lock(hashtextextended(
            concat_ws('/', NEW.tenant_id, NEW.product_id, NEW.location_id), 0));
          SELECT COALESCE(SUM(quantity), 0) INTO balance FROM stock_movements
            WHERE tenant_id = NEW.tenant_id
              AND product_id = NEW.product_id
              AND location_id = NEW.location_id;
          IF balance + NEW.quantity < 0 THEN
            RAISE EXCEPTION 'insufficient_stock'
              USING ERRCODE = 'check_violation', CONSTRAINT = 'stock_non_negative';
          END IF;
          RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER stock_movements_non_negative BEFORE INSERT ON stock_movements
        FOR EACH ROW EXECUTE FUNCTION enforce_non_negative_stock()
        """
    )

    for table in SCOPED:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    for table in ("categories", "suppliers", "locations", "products"):
        op.execute(
            f"""
            CREATE POLICY {table}_tenant ON {table} FOR ALL TO stockpilot_app
            USING (tenant_id = app_current_tenant())
            WITH CHECK (tenant_id = app_current_tenant())
            """
        )
    op.execute(
        """
        CREATE POLICY stock_movements_select ON stock_movements FOR SELECT TO stockpilot_app
        USING (tenant_id = app_current_tenant())
        """
    )
    op.execute(
        """
        CREATE POLICY stock_movements_insert ON stock_movements FOR INSERT TO stockpilot_app
        WITH CHECK (tenant_id = app_current_tenant())
        """
    )

    op.execute("GRANT SELECT, INSERT ON categories TO stockpilot_app")
    op.execute("GRANT UPDATE (name) ON categories TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON suppliers TO stockpilot_app")
    op.execute("GRANT UPDATE (name, contact_email, is_active) ON suppliers TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON locations TO stockpilot_app")
    op.execute("GRANT UPDATE (name, is_active) ON locations TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON products TO stockpilot_app")
    op.execute(
        "GRANT UPDATE (name, category_id, supplier_id, unit, reorder_point, is_active) "
        "ON products TO stockpilot_app"
    )
    op.execute("GRANT SELECT, INSERT ON stock_movements TO stockpilot_app")


def downgrade() -> None:
    for table in ("stock_movements", "products", "locations", "suppliers", "categories"):
        op.drop_table(table)
    op.execute("DROP FUNCTION enforce_non_negative_stock()")
