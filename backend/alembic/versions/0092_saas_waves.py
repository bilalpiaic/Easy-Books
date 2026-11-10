"""Refresh tokens, billing events, deletion requests, RLS shadow policies.

Revision ID: 0092_saas_waves
Revises: 0091_plc_shop_floor
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0092_saas_waves"
down_revision: Union[str, Sequence[str], None] = "0091_plc_shop_floor"
branch_labels = None
depends_on = None


def _create(name: str, *cols, **kw) -> None:
    bind = op.get_bind()
    if bind.dialect.has_table(bind, name):
        return
    op.create_table(name, *cols, **kw)


def upgrade() -> None:
    _create(
        "refreshtoken",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(), nullable=False),
        sa.Column("family_id", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_refresh_token_hash"),
    )
    _create(
        "billingevent",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("provider", "event_id", name="uq_billing_event_provider_id"),
    )
    _create(
        "tenantdeletionrequest",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("requested_by_id", sa.Integer(), nullable=True),
        sa.Column("requested_at", sa.DateTime(), nullable=False),
        sa.Column("purge_after", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
    )

    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    from services.rls import SHADOW_POLICY
    from services.rls_catalog import tables_with_tenant_id

    for table in tables_with_tenant_id():
        if not bind.dialect.has_table(bind, table):
            continue
        op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
        op.execute(sa.text(f'DROP POLICY IF EXISTS eb_tenant_isolation ON "{table}"'))
        op.execute(sa.text(SHADOW_POLICY.format(table=table)))
    op.execute(sa.text("""
        DO $$
        BEGIN
            CREATE ROLE eb_app NOINHERIT;
        EXCEPTION
            WHEN duplicate_object THEN NULL;
        END $$;
    """))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        from services.rls_catalog import tables_with_tenant_id
        for table in tables_with_tenant_id():
            if not bind.dialect.has_table(bind, table):
                continue
            op.execute(sa.text(f'DROP POLICY IF EXISTS eb_tenant_isolation ON "{table}"'))
            op.execute(sa.text(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY'))
    for name in ("tenantdeletionrequest", "billingevent", "refreshtoken"):
        if bind.dialect.has_table(bind, name):
            op.drop_table(name)
