"""LoginAttempt.failed for progressive CAPTCHA failure counting.

Revision ID: 0094_login_attempt_failed
Revises: 0093_paddle_checkout
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0094_login_attempt_failed"
down_revision: Union[str, Sequence[str], None] = "0093_paddle_checkout"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "loginattempt" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("loginattempt")}
    if "failed" in cols:
        return
    with op.batch_alter_table("loginattempt", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "failed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.create_index("ix_loginattempt_failed", ["failed"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "loginattempt" not in insp.get_table_names():
        return
    cols = {c["name"] for c in insp.get_columns("loginattempt")}
    if "failed" not in cols:
        return
    with op.batch_alter_table("loginattempt", schema=None) as batch_op:
        batch_op.drop_index("ix_loginattempt_failed")
        batch_op.drop_column("failed")
