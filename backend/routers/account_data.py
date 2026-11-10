"""Owner export and deletion request (#432)."""
from __future__ import annotations

from fastapi import APIRouter

from services.tenant_portability import export_tenant, owner_or_403, request_deletion
from .common import CurrentUserDep, SessionDep

router = APIRouter(prefix="/api/account", tags=["account"])


@router.get("/export")
def export_company(session: SessionDep, user: CurrentUserDep):
    owner_or_403(user)
    return export_tenant(session, user.tenant_id)


@router.post("/deletion-request")
def ask_deletion(session: SessionDep, user: CurrentUserDep):
    owner_or_403(user)
    row = request_deletion(session, user.tenant_id, user.id)
    return {
        "status": row.status,
        "purge_after": row.purge_after.isoformat(),
        "message": "Deletion is scheduled after a 30-day grace. Purge stays off until a restore drill.",
    }
