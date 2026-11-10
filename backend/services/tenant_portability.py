"""Per-tenant JSON export and SQLite/JSON import into a new tenant (#430, #432).

The JSON shape is what ``import_payload`` reads. Import is dry-run unless
``dry_run`` is false. Healthcare rows are refused while that module is disabled.
Journal lines must balance before any write.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session, select

from db import seed_data
from models import Customer, Tenant, TenantDeletionRequest, User
from services.module_gate import module_disabled

_HC_KEYS = {"patients", "hc_patient", "hc_admission"}


def _dec(value: Any) -> Decimal:
    return Decimal(str(value or 0))


def journal_balanced(lines: list[dict] | None) -> None:
    if not lines:
        return
    debit = sum((_dec(row.get("debit")) for row in lines), Decimal("0"))
    credit = sum((_dec(row.get("credit")) for row in lines), Decimal("0"))
    if debit != credit:
        raise HTTPException(400, f"Journal does not balance ({debit} vs {credit})")


def _reject_healthcare(payload: dict) -> None:
    if not module_disabled("healthcare"):
        return
    present = _HC_KEYS.intersection(payload.keys())
    if present:
        raise HTTPException(
            400,
            "Healthcare import is refused while the module is disabled",
        )


def export_tenant(session: Session, tenant_id: int) -> dict:
    customers = session.exec(select(Customer).where(Customer.tenant_id == tenant_id)).all()
    return {
        "source": "easy-books",
        "version": 1,
        "customers": [
            {"id": c.id, "name": c.name, "email": c.email}
            for c in customers
        ],
        "journal": [],
    }


def payload_from_sqlite(path: str) -> dict:
    con = sqlite3.connect(path)
    try:
        tables = {
            row[0]
            for row in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        payload: dict[str, Any] = {"source": "sqlite", "version": 1}
        if "hc_patient" in tables:
            payload["hc_patient"] = []
        if "customer" in tables:
            payload["customers"] = [
                {"id": r[0], "name": r[1], "email": r[2]}
                for r in con.execute("SELECT id, name, email FROM customer")
            ]
        else:
            payload["customers"] = []
        payload["journal"] = []
        return payload
    finally:
        con.close()


def import_payload(
    session: Session,
    payload: dict,
    *,
    company_name: str,
    dry_run: bool = True,
    business_model: str = "simple",
) -> dict:
    if not isinstance(payload, dict):
        raise HTTPException(400, "Import payload must be an object")
    _reject_healthcare(payload)
    journal = payload.get("journal") or []
    journal_balanced(journal)
    customers = payload.get("customers") or []
    summary = {
        "dry_run": dry_run,
        "customers": len(customers),
        "journal_lines": len(journal),
        "balanced": True,
    }
    if dry_run:
        return summary

    tenant = Tenant(
        name=company_name,
        business_model=business_model if business_model in {
            "simple", "services", "trader", "manufacturing", "telecom_franchise",
            "pra_einvoice", "hospital", "yarn_spinning", "textile_processing",
        } else "simple",
        enabled_modules=json.dumps(["base"]),
    )
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    seed_data(tenant.id, session=session)

    id_map: dict[int, int] = {}
    for row in customers:
        created = Customer(
            tenant_id=tenant.id,
            name=row.get("name") or "Imported customer",
            email=row.get("email"),
        )
        session.add(created)
        session.flush()
        if row.get("id") is not None:
            id_map[int(row["id"])] = created.id
    session.commit()
    summary["tenant_id"] = tenant.id
    summary["customer_id_map"] = id_map
    return summary


def request_deletion(session: Session, tenant_id: int, user_id: int) -> TenantDeletionRequest:
    existing = session.exec(
        select(TenantDeletionRequest).where(
            TenantDeletionRequest.tenant_id == tenant_id,
            TenantDeletionRequest.status == "pending",
        )
    ).first()
    if existing:
        return existing
    row = TenantDeletionRequest(
        tenant_id=tenant_id,
        requested_by_id=user_id,
        purge_after=datetime.utcnow() + timedelta(days=30),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def purge_if_due(session: Session, tenant_id: int) -> dict:
    if (os_flag()) is not True:
        raise HTTPException(403, "Tenant purge is disabled until a restore drill")
    row = session.exec(
        select(TenantDeletionRequest).where(
            TenantDeletionRequest.tenant_id == tenant_id,
            TenantDeletionRequest.status == "pending",
        )
    ).first()
    if row is None:
        raise HTTPException(404, "No pending deletion request")
    if row.purge_after > datetime.utcnow():
        raise HTTPException(409, "Deletion is still inside the 30-day grace")
    tenant = session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(404, "Tenant not found")
    for customer in session.exec(select(Customer).where(Customer.tenant_id == tenant_id)).all():
        session.delete(customer)
    tenant.is_suspended = True
    tenant.name = f"[purged] {tenant.name}"[:200]
    row.status = "purged"
    session.add(tenant)
    session.add(row)
    session.commit()
    return {"purged": True, "tenant_id": tenant_id}


def os_flag() -> bool:
    import os
    return (os.environ.get("PURGE_TENANTS") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def owner_or_403(user: User) -> None:
    if (user.role or "").lower() != "owner":
        raise HTTPException(403, "Only the company owner can export or delete")
