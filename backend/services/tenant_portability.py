"""Per-tenant JSON export and SQLite/JSON import into a new tenant (#430, #432).

The JSON shape is what ``import_payload`` reads: customers, invoices, and
journal lines keyed by chart-of-accounts code. ``payload_from_sqlite`` reads
that shape out of a desktop SQLite file. Import is dry-run unless ``dry_run``
is false. Healthcare rows are refused while that module is disabled. Journal
lines must balance, and a real import posts them on a new tenant with new
primary keys (source ids are never reused).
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
from models import (
    Account,
    Customer,
    Invoice,
    JournalEntry,
    Tenant,
    TenantDeletionRequest,
    Transaction,
    User,
)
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
    invoices = session.exec(select(Invoice).where(Invoice.tenant_id == tenant_id)).all()
    entries = session.exec(
        select(JournalEntry).where(JournalEntry.tenant_id == tenant_id)
    ).all()
    journal: list[dict] = []
    for entry in entries:
        account = session.get(Account, entry.account_id)
        txn = session.get(Transaction, entry.transaction_id)
        journal.append({
            "jv_number": txn.jv_number if txn else None,
            "date": txn.date if txn else None,
            "description": txn.description if txn else None,
            "account_code": account.code if account else None,
            "debit": str(entry.debit),
            "credit": str(entry.credit),
        })
    return {
        "source": "easy-books",
        "version": 1,
        "customers": [
            {"id": c.id, "name": c.name, "email": c.email}
            for c in customers
        ],
        "invoices": [
            {
                "id": inv.id,
                "number": inv.number,
                "customer_id": inv.customer_id,
                "issue_date": inv.issue_date,
                "due_date": inv.due_date,
                "total": str(inv.total),
                "status": inv.status,
                "description": inv.description,
            }
            for inv in invoices
        ],
        "journal": journal,
    }


_SQLITE_CUSTOMER = ("id", "name", "email")
_SQLITE_INVOICE = (
    "id", "number", "customer_id", "issue_date", "due_date", "total", "status", "description",
)
_SQLITE_JOURNAL = ("jv_number", "date", "description", "account_code", "debit", "credit")


def _sqlite_rows(con: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> list[dict]:
    present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    use = [col for col in columns if col in present]
    if not use:
        return []
    sql = "SELECT " + ", ".join(use) + f" FROM {table}"
    return [dict(zip(use, row)) for row in con.execute(sql)]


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
        payload["customers"] = (
            _sqlite_rows(con, "customer", _SQLITE_CUSTOMER) if "customer" in tables else []
        )
        if "invoice" in tables:
            payload["invoices"] = _sqlite_rows(con, "invoice", _SQLITE_INVOICE)
        payload["journal"] = (
            _sqlite_rows(con, "journal", _SQLITE_JOURNAL) if "journal" in tables else []
        )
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
    invoices = payload.get("invoices") or []
    summary = {
        "dry_run": dry_run,
        "customers": len(customers),
        "invoices": len(invoices),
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

    for row in invoices:
        source_customer = row.get("customer_id")
        customer_id = None
        if source_customer is not None:
            customer_id = id_map.get(int(source_customer))
            if customer_id is None:
                raise HTTPException(400, "Invoice refers to a customer that is not in the import")
        issue = str(row.get("issue_date") or "2026-01-01")
        session.add(Invoice(
            tenant_id=tenant.id,
            number=str(row.get("number") or "IMP"),
            customer_id=customer_id,
            issue_date=issue,
            due_date=str(row.get("due_date") or issue),
            description=row.get("description"),
            subtotal=_dec(row.get("total")),
            total=_dec(row.get("total")),
            status=str(row.get("status") or "posted"),
        ))

    debit, credit = _post_imported_journal(session, tenant.id, journal)
    session.commit()
    summary["tenant_id"] = tenant.id
    summary["customer_id_map"] = {str(old): new for old, new in id_map.items()}
    summary["trial_balance"] = {"debit": str(debit), "credit": str(credit)}
    return summary


def _post_imported_journal(session: Session, tenant_id: int, journal: list) -> tuple[Decimal, Decimal]:
    """Post imported lines onto the new chart. Source voucher numbers are kept.

    Each voucher must balance on its own, and every line must name a postable
    leaf account that seed_data created for this tenant.
    """
    if not journal:
        return Decimal("0"), Decimal("0")
    accounts = {
        account.code: account
        for account in session.exec(select(Account).where(Account.tenant_id == tenant_id))
    }
    groups: dict[str, list] = {}
    for line in journal:
        code = str(line.get("account_code") or "").strip()
        if not code:
            raise HTTPException(400, "Journal line is missing account_code")
        account = accounts.get(code)
        if account is None or account.is_group or not account.is_active:
            raise HTTPException(400, f"Account {code} is not a postable account in the new company")
        debit = _dec(line.get("debit"))
        credit = _dec(line.get("credit"))
        if debit < 0 or credit < 0 or (debit > 0 and credit > 0) or (debit == 0 and credit == 0):
            raise HTTPException(400, "Journal line must be single-sided")
        groups.setdefault(str(line.get("jv_number") or "IMP-1"), []).append(
            (line, account, debit, credit)
        )

    total_debit = Decimal("0")
    total_credit = Decimal("0")
    for jv_number, lines in groups.items():
        journal_balanced([{"debit": debit, "credit": credit} for _, _, debit, credit in lines])
        first = lines[0][0]
        txn = Transaction(
            tenant_id=tenant_id,
            jv_number=jv_number[:40],
            voucher_type="JV",
            date=str(first.get("date") or "2026-01-01"),
            description=(str(first.get("description"))[:500] if first.get("description") else "Imported journal"),
        )
        session.add(txn)
        session.flush()
        for _, account, debit, credit in lines:
            session.add(JournalEntry(
                tenant_id=tenant_id,
                transaction_id=txn.id,
                account_id=account.id,
                debit=debit,
                credit=credit,
            ))
            total_debit += debit
            total_credit += credit
    return total_debit, total_credit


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
