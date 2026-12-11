"""enumerate active tenants for the scheduled scan without weakening RLS

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    # FORCE RLS applies to the table owner too, so the role that owns the function needs a
    # policy of its own. TO CURRENT_USER binds it to whichever role runs this migration.
    # stockpilot_app gets no new policy and no new grant on tenants.
    op.execute(
        "CREATE POLICY tenants_scan_select ON tenants FOR SELECT TO CURRENT_USER USING (is_active)"
    )
    op.execute(
        """
        CREATE FUNCTION app_active_tenant_ids() RETURNS SETOF uuid
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
        AS $$ SELECT id FROM public.tenants WHERE is_active $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app_active_tenant_ids() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app_active_tenant_ids() TO stockpilot_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION app_active_tenant_ids()")
    op.execute("DROP POLICY tenants_scan_select ON tenants")
