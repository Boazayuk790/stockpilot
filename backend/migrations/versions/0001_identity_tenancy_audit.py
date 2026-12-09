"""identity, tenancy, audit, row level security

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def _uuid_pk() -> sa.Column[sa.Uuid]:
    return sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False)


def _created_at() -> sa.Column[sa.DateTime]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )


def _is_active() -> sa.Column[sa.Boolean]:
    return sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False)


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'stockpilot_app') THEN
            RAISE EXCEPTION 'role stockpilot_app must be provisioned before migrating';
          END IF;
          IF EXISTS (SELECT 1 FROM pg_roles
                     WHERE rolname = 'stockpilot_app' AND (rolsuper OR rolbypassrls)) THEN
            RAISE EXCEPTION 'stockpilot_app must be NOSUPERUSER and NOBYPASSRLS';
          END IF;
        END $$;
        """
    )

    op.create_table(
        "tenants",
        _uuid_pk(),
        sa.Column("name", sa.Text(), nullable=False),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        sa.CheckConstraint(
            "char_length(name) BETWEEN 1 AND 120", name=op.f("ck_tenants_name_length")
        ),
    )
    op.create_table(
        "users",
        _uuid_pk(),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
    )
    op.create_table(
        "memberships",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        _is_active(),
        _created_at(),
        sa.PrimaryKeyConstraint("user_id", "tenant_id", name="pk_memberships"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_memberships_user_id_users"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_memberships_tenant_id_tenants"
        ),
        sa.CheckConstraint(
            "role IN ('owner', 'manager', 'staff', 'viewer')",
            name=op.f("ck_memberships_role_valid"),
        ),
    )
    op.create_index("ix_memberships_tenant_id", "memberships", ["tenant_id"])
    op.create_table(
        "refresh_tokens",
        _uuid_pk(),
        sa.Column("family_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        _created_at(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_refresh_tokens"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="fk_refresh_tokens_user_id_users"),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name="fk_refresh_tokens_tenant_id_tenants"
        ),
        sa.UniqueConstraint("token_hash", name="uq_refresh_tokens_token_hash"),
    )
    op.create_index("ix_refresh_tokens_family_id", "refresh_tokens", ["family_id"])
    op.create_index("ix_refresh_tokens_user_id", "refresh_tokens", ["user_id"])
    op.create_table(
        "audit_logs",
        _uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=True),
        sa.Column("entity_id", sa.Text(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("request_id", sa.Text(), nullable=True),
        sa.Column(
            "details",
            sa.dialects.postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        _created_at(),
        sa.PrimaryKeyConstraint("id", name="pk_audit_logs"),
        sa.CheckConstraint(
            "outcome IN ('success', 'failure')", name=op.f("ck_audit_logs_outcome_valid")
        ),
    )
    op.create_index("ix_audit_logs_tenant_id_created_at", "audit_logs", ["tenant_id", "created_at"])

    # Tenant context. Unset or empty means NULL, so policies match no rows (fail closed).
    op.execute(
        """
        CREATE FUNCTION app_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS
        $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;
        """
    )
    op.execute(
        """
        CREATE FUNCTION app_current_user() RETURNS uuid LANGUAGE sql STABLE AS
        $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
        """
    )

    for table in ("tenants", "memberships", "audit_logs"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    # tenants
    op.execute(
        """
        CREATE POLICY tenants_select ON tenants FOR SELECT TO stockpilot_app
        USING (
          id = app_current_tenant()
          OR id IN (SELECT tenant_id FROM memberships WHERE user_id = app_current_user())
        )
        """
    )
    op.execute(
        """
        CREATE POLICY tenants_insert ON tenants FOR INSERT TO stockpilot_app
        WITH CHECK (id = app_current_tenant())
        """
    )
    op.execute(
        """
        CREATE POLICY tenants_update ON tenants FOR UPDATE TO stockpilot_app
        USING (id = app_current_tenant()) WITH CHECK (id = app_current_tenant())
        """
    )

    # memberships
    op.execute(
        """
        CREATE POLICY memberships_select ON memberships FOR SELECT TO stockpilot_app
        USING (tenant_id = app_current_tenant() OR user_id = app_current_user())
        """
    )
    op.execute(
        """
        CREATE POLICY memberships_insert ON memberships FOR INSERT TO stockpilot_app
        WITH CHECK (tenant_id = app_current_tenant())
        """
    )
    op.execute(
        """
        CREATE POLICY memberships_update ON memberships FOR UPDATE TO stockpilot_app
        USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())
        """
    )
    op.execute(
        """
        CREATE POLICY memberships_delete ON memberships FOR DELETE TO stockpilot_app
        USING (tenant_id = app_current_tenant())
        """
    )

    # audit_logs: tenant-less rows are for security events with no tenant (e.g. failed login)
    op.execute(
        """
        CREATE POLICY audit_logs_select ON audit_logs FOR SELECT TO stockpilot_app
        USING (tenant_id = app_current_tenant())
        """
    )
    op.execute(
        """
        CREATE POLICY audit_logs_insert ON audit_logs FOR INSERT TO stockpilot_app
        WITH CHECK (tenant_id IS NULL OR tenant_id = app_current_tenant())
        """
    )

    # Least privilege. Nothing is granted by default; audit_logs is insert/select only.
    op.execute("GRANT USAGE ON SCHEMA public TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON users TO stockpilot_app")
    op.execute("GRANT UPDATE (password_hash, is_active) ON users TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON tenants TO stockpilot_app")
    op.execute("GRANT UPDATE (name, is_active) ON tenants TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON memberships TO stockpilot_app")
    op.execute("GRANT UPDATE (role, is_active) ON memberships TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON refresh_tokens TO stockpilot_app")
    op.execute("GRANT UPDATE (used_at, revoked_at) ON refresh_tokens TO stockpilot_app")
    op.execute("GRANT SELECT, INSERT ON audit_logs TO stockpilot_app")


def downgrade() -> None:
    # tenants_select reads memberships, so it must be dropped before that table
    op.execute("DROP POLICY tenants_select ON tenants")
    for table in ("audit_logs", "refresh_tokens", "memberships", "users", "tenants"):
        op.drop_table(table)
    op.execute("DROP FUNCTION app_current_user()")
    op.execute("DROP FUNCTION app_current_tenant()")
