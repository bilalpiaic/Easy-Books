"""Server-issued Paddle checkout rows.

Revision ID: 0093_paddle_checkout
Revises: 0092_saas_waves
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0093_paddle_checkout"
down_revision: Union[str, Sequence[str], None] = "0092_saas_waves"
branch_labels = None
depends_on = None


def _create(name: str, *cols, **kw) -> None:
    bind = op.get_bind()
    if bind.dialect.has_table(bind, name):
        return
    op.create_table(name, *cols, **kw)


def upgrade() -> None:
    _create(
        "paddlecheckout",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("checkout_ref", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.Integer(), nullable=False),
        sa.Column("plan", sa.String(), nullable=False),
        sa.Column("price_id", sa.String(), nullable=False),
        sa.Column("paddle_subscription_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("checkout_ref", name="uq_paddle_checkout_ref"),
        sa.UniqueConstraint("paddle_subscription_id", name="uq_paddle_checkout_subscription"),
    )
    bind = op.get_bind()
    if bind.dialect.name != "postgresql" or not bind.dialect.has_table(bind, "paddlecheckout"):
        return
    from services.rls import SHADOW_POLICY

    op.execute(sa.text('ALTER TABLE "paddlecheckout" ENABLE ROW LEVEL SECURITY'))
    op.execute(sa.text('DROP POLICY IF EXISTS eb_tenant_isolation ON "paddlecheckout"'))
    op.execute(sa.text(SHADOW_POLICY.format(table="paddlecheckout")))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql" and bind.dialect.has_table(bind, "paddlecheckout"):
        op.execute(sa.text('DROP POLICY IF EXISTS eb_tenant_isolation ON "paddlecheckout"'))
        op.execute(sa.text('ALTER TABLE "paddlecheckout" DISABLE ROW LEVEL SECURITY'))
    if bind.dialect.has_table(bind, "paddlecheckout"):
        op.drop_table("paddlecheckout")
