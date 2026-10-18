"""voucher_backfill

One-time backfill that infers each existing transaction's voucher type from
its source document (Invoice, Bill, PaymentReceived, BillPayment, CreditNote,
DebitNote) and renumbers per type in chronological (date, id) order, preserving
the original number in ``legacy_jv_number``.

Must not load live SQLModel entities — this revision sits before 0041_wave_bcd
added ``tenant.plan``. Selecting ``Tenant`` against a historical desktop DB
raises ``no such column: tenant.plan`` (Easy-Books 3.1.3).

Idempotency is guaranteed by the ``legacy_jv_number IS NULL`` guard inside
``backfill_vouchers_on_bind`` — rows already processed are skipped on re-run.

Revision ID: a1b2c3d4e5f6
Revises: 9ea44fbcd894
Create Date: 2026-06-06
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, Sequence[str], None] = "9ea44fbcd894"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Iterate all tenants and backfill their voucher types / numbers."""
    import os
    import sys

    # Make sure the backend package is importable from within the Alembic context.
    _here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if _here not in sys.path:
        sys.path.insert(0, _here)

    from services.voucher_backfill import backfill_all_tenants_on_bind

    backfill_all_tenants_on_bind(op.get_bind())


def downgrade() -> None:
    """Downgrade is intentionally a no-op.

    The legacy_jv_number column (added in the previous migration) still holds
    the original numbers; restoring them would require reversing the renumber.
    Since this is a data migration on historical data that callers should not
    rely on, we do not attempt a rollback.  To fully undo: restore from backup.
    """
    pass
