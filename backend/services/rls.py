"""Postgres RLS helpers (#432).

Migrations enable RLS and install a shadow policy: a session that has not set
``app.tenant_id`` still sees rows (the table owner also bypasses RLS until
FORCE). ``RLS_ENFORCE=true`` replaces that policy so a missing GUC hides
rows, and forces RLS for the table owner.

Consolidation and intercompany call ``widen_scope()`` so one request may
read member tenants on purpose.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar

from sqlalchemy import text

_widen: ContextVar[bool] = ContextVar("eb_rls_widen", default=False)

SHADOW_POLICY = """
CREATE POLICY eb_tenant_isolation ON "{table}"
USING (
  current_setting('app.widen_scope', true) = '1'
  OR current_setting('app.tenant_id', true) IS NULL
  OR current_setting('app.tenant_id', true) = ''
  OR tenant_id::text = current_setting('app.tenant_id', true)
)
""".strip()

ENFORCE_POLICY = """
CREATE POLICY eb_tenant_isolation ON "{table}"
USING (
  current_setting('app.widen_scope', true) = '1'
  OR tenant_id::text = current_setting('app.tenant_id', true)
)
""".strip()


@contextmanager
def widen_scope():
    token = _widen.set(True)
    try:
        yield
    finally:
        _widen.reset(token)


def widen_active() -> bool:
    return _widen.get()


def apply_tenant_guc(session, tenant_id: int | None) -> None:
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return
    widened = widen_active()
    session.execute(
        text("SELECT set_config('app.widen_scope', :w, true)"),
        {"w": "1" if widened else "0"},
    )
    session.execute(
        text("SELECT set_config('app.tenant_id', :t, true)"),
        {"t": "" if widened or tenant_id is None else str(tenant_id)},
    )


def apply_enforce_if_configured() -> None:
    """Swap shadow policies for enforce policies when RLS_ENFORCE=true."""
    if (os.environ.get("RLS_ENFORCE") or "").strip().lower() not in ("1", "true", "yes", "on"):
        return
    from db import engine
    if engine.dialect.name != "postgresql":
        return
    from services.rls_catalog import tables_with_tenant_id

    with engine.begin() as conn:
        for table in tables_with_tenant_id():
            conn.execute(text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))
            conn.execute(text(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY'))
            conn.execute(text(f'DROP POLICY IF EXISTS eb_tenant_isolation ON "{table}"'))
            conn.execute(text(ENFORCE_POLICY.format(table=table)))
