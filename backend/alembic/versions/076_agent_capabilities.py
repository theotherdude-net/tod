"""Which kinds of check each remote agent says it can run.

Revision ID: 076
Revises: 075
"""

from alembic import op

revision = "076"
down_revision = "075"
branch_labels = None
depends_on = None


def upgrade():
    # NULL: the agent has never said, as agents before version 10 never do.
    op.execute("""ALTER TABLE remote_agents ADD COLUMN capabilities jsonb
        CHECK (capabilities IS NULL OR
               (jsonb_typeof(capabilities)='array' AND octet_length(capabilities::text) <= 256))""")

    # People choosing where a check runs see an agent's name and abilities, never its secrets.
    # The organization is the one the session is already confined to.
    op.execute("""CREATE FUNCTION check_places()
        RETURNS TABLE(id uuid,label text,capabilities jsonb)
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
            SELECT a.id,a.label::text,a.capabilities FROM public.remote_agents a
            WHERE a.revoked_at IS NULL AND a.tenant_id=
                nullif(current_setting('app.current_tenant',true),'')::uuid
        $$""")
    op.execute("REVOKE ALL ON FUNCTION check_places() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION check_places() TO app_user")


def downgrade():
    op.execute("DROP FUNCTION check_places()")
    op.execute("ALTER TABLE remote_agents DROP COLUMN capabilities")
