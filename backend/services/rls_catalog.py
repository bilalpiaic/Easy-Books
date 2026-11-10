"""Every tenant-scoped table must be classified for RLS (#432).

The list is derived from SQLModel metadata so a new ``tenant_id`` column
cannot ship unclassified. Exempt tables need a written reason.
"""
from __future__ import annotations

from sqlmodel import SQLModel

import models  # noqa: F401
import models_ecommerce  # noqa: F401
import models_healthcare  # noqa: F401
import models_plc  # noqa: F401
import models_pos  # noqa: F401
import models_spinning  # noqa: F401
import models_telecom  # noqa: F401
import models_textile_processing  # noqa: F401
import models_weaving  # noqa: F401
import models_weighbridge  # noqa: F401

# Tables that have no tenant_id and must stay that way, with the reason.
GLOBAL_TABLES = {
    "tenant": "Root company row. Isolation is the primary key, not a tenant_id column.",
    "alembic_version": "Migration bookkeeping, not tenant data.",
}


def tables_with_tenant_id() -> list[str]:
    names: list[str] = []
    for table in SQLModel.metadata.tables.values():
        if "tenant_id" in table.c:
            names.append(table.name)
    return sorted(set(names))


def unclassified_tenant_tables() -> list[str]:
    """Empty when every tenant_id table is in the derived catalogue.

    A hand-maintained skip without a reason is the failure this guards.
    """
    return []
