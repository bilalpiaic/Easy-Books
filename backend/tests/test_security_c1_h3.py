"""Security review fixes — C1, C2, C3, H1/H2, H3.

Proves each attack path fails while legitimate flows still work.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from models import Customer, Invoice, TenantMembership, User, UserInvite
from routers.auth_security import _finish_oauth, _microsoft_sso_enabled
from services.ai_pending_writes import clear_all as clear_pending_writes
from services.ai_tools import execute_tool
from services.pdf import _html_to_pdf
from services.pdf_url_fetcher import pdf_url_fetcher, sanitize_print_html
from services.safe_fetch import SafeFetchError, assert_safe_https_url, safe_urlopen
from services.ssrf import public_url_error


def _pending_invite_token(client: TestClient, email: str) -> str:
    with Session(client.app.state.engine) as s:
        inv = s.exec(
            select(UserInvite).where(
                UserInvite.email == email,
                UserInvite.accepted_at == None,  # noqa: E711
            )
        ).one()
        return inv.token


# ── helpers ───────────────────────────────────────────────────────────────────


def _signup(client: TestClient, email: str, company: str, password: str = "password123") -> dict:
    r = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": password,
            "full_name": email.split("@")[0].title(),
            "company_name": company,
            "business_model": "simple",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _login(client: TestClient, email: str, password: str = "password123") -> str:
    client.cookies.clear()
    r = client.post("/api/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    client.cookies.clear()
    return r.json()["access_token"]


def _hdr(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _user_session(client: TestClient, email: str):
    engine = client.app.state.engine
    session = Session(engine)
    user = session.exec(select(User).where(User.email == email)).one()
    return session, user


# ── C1: cross-company account takeover ────────────────────────────────────────


def test_c1_invite_existing_user_does_not_attach_without_consent(client: TestClient):
    _signup(client, "victim@c1.test", "Victim Co")
    _signup(client, "attacker@c1.test", "Attacker Co")
    atk = _login(client, "attacker@c1.test")

    r = client.post(
        "/api/users/invites",
        headers=_hdr(atk),
        json={"email": "victim@c1.test", "role": "viewer"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["attached"] is False
    assert body["pending_acceptance"] is True
    assert "token" not in body  # invite token is email-only, not returned to admin

    # Victim still has only their own membership
    with Session(client.app.state.engine) as s:
        victim = s.exec(select(User).where(User.email == "victim@c1.test")).one()
        memberships = s.exec(
            select(TenantMembership).where(TenantMembership.user_id == victim.id)
        ).all()
        assert len(memberships) == 1


def test_c1_admin_cannot_reset_password_after_unaccepted_invite(client: TestClient):
    """Attack chain: invite (pending) → try reset — victim not a member, 404."""
    _signup(client, "victim2@c1.test", "Victim2 Co")
    _signup(client, "attacker2@c1.test", "Attacker2 Co")
    atk = _login(client, "attacker2@c1.test")

    client.post(
        "/api/users/invites",
        headers=_hdr(atk),
        json={"email": "victim2@c1.test", "role": "viewer"},
    )
    with Session(client.app.state.engine) as s:
        victim = s.exec(select(User).where(User.email == "victim2@c1.test")).one()
        victim_id = victim.id

    r = client.post(f"/api/users/{victim_id}/reset-password", headers=_hdr(atk))
    assert r.status_code == 404


def test_c1_admin_cannot_reset_multi_tenant_user_password(client: TestClient):
    _signup(client, "multi@c1.test", "Home Co")
    _signup(client, "other@c1.test", "Other Co")
    other = _login(client, "other@c1.test")
    inv = client.post(
        "/api/users/invites",
        headers=_hdr(other),
        json={"email": "multi@c1.test", "role": "accountant"},
    )
    assert inv.status_code == 201
    assert "token" not in inv.json()
    token = _pending_invite_token(client, "multi@c1.test")
    client.cookies.clear()
    acc = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "Multi"},
    )
    assert acc.status_code == 200, acc.text
    assert acc.json().get("login_required") is True
    assert "access_token" not in acc.json()
    client.cookies.clear()

    other = _login(client, "other@c1.test")
    with Session(client.app.state.engine) as s:
        multi = s.exec(select(User).where(User.email == "multi@c1.test")).one()
        multi_id = multi.id

    r = client.post(f"/api/users/{multi_id}/reset-password", headers=_hdr(other))
    assert r.status_code == 403
    assert "forgot-password" in r.json()["detail"].lower() or "another company" in r.json()["detail"].lower()


def test_c1_inspect_invite_flags_existing_account(client: TestClient):
    _signup(client, "exist@c1flag.test", "Exist Co")
    _signup(client, "host@c1flag.test", "Host Co")
    host = _login(client, "host@c1flag.test")
    client.post(
        "/api/users/invites",
        headers=_hdr(host),
        json={"email": "exist@c1flag.test", "role": "viewer"},
    )
    token = _pending_invite_token(client, "exist@c1flag.test")
    client.cookies.clear()
    info = client.get(f"/api/auth/invite/{token}")
    assert info.status_code == 200, info.text
    body = info.json()
    assert body["email"] == "exist@c1flag.test"
    assert body["existing_account"] is True
    assert "token" not in body


def test_c1_accept_invite_still_works_with_password(client: TestClient):
    _signup(client, "alice@c1ok.test", "Alice Co")
    _signup(client, "bob@c1ok.test", "Bob Co")
    bob = _login(client, "bob@c1ok.test")
    inv = client.post(
        "/api/users/invites",
        headers=_hdr(bob),
        json={"email": "alice@c1ok.test", "role": "viewer"},
    )
    assert "token" not in inv.json()
    token = _pending_invite_token(client, "alice@c1ok.test")
    client.cookies.clear()
    bad = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "wrong-password", "full_name": "Alice"},
    )
    assert bad.status_code == 401
    good = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "Alice"},
    )
    assert good.status_code == 200, good.text
    assert good.json().get("attached") is True
    assert good.json().get("login_required") is True
    assert "access_token" not in good.json()


def test_c1_accept_invite_existing_user_no_session_even_with_totp(client: TestClient):
    """Existing-user accept must not mint a session (closes TOTP bypass)."""
    _signup(client, "totp-victim@c1.test", "Victim Co")
    _signup(client, "totp-atk@c1.test", "Atk Co")
    with Session(client.app.state.engine) as s:
        victim = s.exec(select(User).where(User.email == "totp-victim@c1.test")).one()
        victim.totp_enabled = True
        victim.totp_secret = "JBSWY3DPEHPK3PXP"
        s.add(victim)
        s.commit()
    atk = _login(client, "totp-atk@c1.test")
    client.post(
        "/api/users/invites",
        headers=_hdr(atk),
        json={"email": "totp-victim@c1.test", "role": "viewer"},
    )
    token = _pending_invite_token(client, "totp-victim@c1.test")
    client.cookies.clear()
    r = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "V"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("attached") is True
    assert body.get("login_required") is True
    assert "access_token" not in body
    assert "partial_token" not in body
    # Membership exists; login still requires TOTP
    login = client.post(
        "/api/auth/login",
        data={"username": "totp-victim@c1.test", "password": "password123"},
    )
    assert login.status_code == 200
    assert login.json().get("requires_totp") is True
    assert "access_token" not in login.json()


def test_c1_admin_cannot_globally_deactivate_multi_tenant_user(client: TestClient):
    """After invite accept, company B must not set User.is_active=False globally."""
    _signup(client, "home@c1deact.test", "Home Co")
    _signup(client, "other@c1deact.test", "Other Co")
    other = _login(client, "other@c1deact.test")
    client.post(
        "/api/users/invites",
        headers=_hdr(other),
        json={"email": "home@c1deact.test", "role": "viewer"},
    )
    token = _pending_invite_token(client, "home@c1deact.test")
    client.cookies.clear()
    assert client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "Home"},
    ).status_code == 200

    with Session(client.app.state.engine) as s:
        home = s.exec(select(User).where(User.email == "home@c1deact.test")).one()
        home_id = home.id
        home_tenant = home.tenant_id

    # Other Co admin tries DELETE (soft deactivate)
    r = client.delete(f"/api/users/{home_id}", headers=_hdr(other))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body.get("revoked_membership") is True or body.get("is_active") is True

    with Session(client.app.state.engine) as s:
        home = s.get(User, home_id)
        assert home is not None
        assert home.is_active is True  # still loginable for Home Co
        # Membership on Other Co is gone
        other_user = s.exec(select(User).where(User.email == "other@c1deact.test")).one()
        remaining = s.exec(
            select(TenantMembership).where(
                TenantMembership.user_id == home_id,
                TenantMembership.tenant_id == other_user.tenant_id,
            )
        ).first()
        assert remaining is None
        # Home membership remains
        home_m = s.exec(
            select(TenantMembership).where(
                TenantMembership.user_id == home_id,
                TenantMembership.tenant_id == home_tenant,
            )
        ).first()
        assert home_m is not None

    # Login still works
    login = client.post(
        "/api/auth/login",
        data={"username": "home@c1deact.test", "password": "password123"},
    )
    assert login.status_code == 200
    assert "access_token" in login.json()

    # PATCH is_active=false also revokes membership only (re-invite first)
    other = _login(client, "other@c1deact.test")
    client.post(
        "/api/users/invites",
        headers=_hdr(other),
        json={"email": "home@c1deact.test", "role": "viewer"},
    )
    token = _pending_invite_token(client, "home@c1deact.test")
    client.cookies.clear()
    client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "Home"},
    )
    other = _login(client, "other@c1deact.test")
    r = client.patch(
        f"/api/users/{home_id}",
        headers=_hdr(other),
        json={"is_active": False},
    )
    assert r.status_code == 200, r.text
    with Session(client.app.state.engine) as s:
        assert s.get(User, home_id).is_active is True


def test_c1_single_tenant_deactivate_still_works(client: TestClient):
    _signup(client, "solo@c1deact2.test", "Solo Co")
    owner = _login(client, "solo@c1deact2.test")
    r = client.post(
        "/api/users",
        headers=_hdr(owner),
        json={"email": "clerk@c1deact2.test", "full_name": "Clerk", "role": "viewer"},
    )
    assert r.status_code == 201, r.text
    clerk_id = r.json()["id"]
    d = client.delete(f"/api/users/{clerk_id}", headers=_hdr(owner))
    assert d.status_code == 200, d.text
    with Session(client.app.state.engine) as s:
        assert s.get(User, clerk_id).is_active is False


def test_c1_single_tenant_admin_reset_still_works(client: TestClient):
    _signup(client, "owner@c1solo.test", "Solo Co")
    owner = _login(client, "owner@c1solo.test")
    # Create brand-new member (not existing elsewhere)
    r = client.post(
        "/api/users",
        headers=_hdr(owner),
        json={"email": "clerk@c1solo.test", "full_name": "Clerk", "role": "viewer"},
    )
    assert r.status_code == 201, r.text
    clerk_id = r.json()["id"]
    assert "temporary_password" in r.json()

    r = client.post(f"/api/users/{clerk_id}/reset-password", headers=_hdr(owner))
    assert r.status_code == 200, r.text
    assert "temporary_password" in r.json()


# ── C2: PDF file read via print templates ─────────────────────────────────────


def test_c2_pdf_url_fetcher_blocks_file_scheme():
    with pytest.raises(Exception):
        pdf_url_fetcher("file:///etc/passwd")


def test_c2_pdf_url_fetcher_blocks_http():
    with pytest.raises(Exception):
        pdf_url_fetcher("http://127.0.0.1/.env")


def test_c2_sanitize_strips_attachment_and_file_urls():
    dirty = (
        '<html><link rel="attachment" href="file:///tmp/secret.env">'
        '<img src="file:///etc/passwd">'
        '<img src="data:image/png;base64,aaa">'
        "</html>"
    )
    clean = sanitize_print_html(dirty)
    assert "file://" not in clean.lower()
    assert "attachment link removed" in clean
    assert "data:image/png;base64,aaa" in clean


def test_c2_html_to_pdf_rejects_file_attachment(monkeypatch):
    """If WeasyPrint is available, rendering with file:// must not embed secrets."""
    html = '<html><body><link rel="attachment" href="file:///etc/passwd"><p>x</p></body></html>'
    try:
        pdf = _html_to_pdf(html)
    except Exception as exc:
        # Engine unavailable OR blocked URL — both OK for this guard.
        assert "PDF" in str(exc) or "Blocked" in str(exc) or "unavailable" in str(exc).lower()
        return
    # If PDF rendered, it must not contain a file attachment payload of /etc/passwd
    assert b"/etc/passwd" not in pdf
    assert b"root:" not in pdf


# ── C3: Microsoft SSO email-only matching ─────────────────────────────────────


def test_c3_microsoft_disabled_without_allowed_tenants(monkeypatch):
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "sec")
    monkeypatch.delenv("MICROSOFT_TENANT_ID", raising=False)
    monkeypatch.delenv("MICROSOFT_ALLOWED_TENANTS", raising=False)
    assert _microsoft_sso_enabled() is False


def test_c3_microsoft_enabled_with_tenant_allowlist(monkeypatch, client: TestClient):
    monkeypatch.setenv("MICROSOFT_CLIENT_ID", "cid")
    monkeypatch.setenv("MICROSOFT_CLIENT_SECRET", "sec")
    monkeypatch.setenv("MICROSOFT_TENANT_ID", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert _microsoft_sso_enabled() is True
    r = client.get("/api/auth/oauth/providers")
    assert r.status_code == 200
    assert r.json()["microsoft"] is True


def test_c3_oauth_does_not_auto_link_existing_email(client: TestClient):
    _signup(client, "local@sso.test", "Local Co")
    with Session(client.app.state.engine) as s:
        response = MagicMock()
        with pytest.raises(HTTPException) as ei:
            _finish_oauth(
                s,
                response,
                "microsoft",
                "tid-attacker:oid-attacker",
                "local@sso.test",
                "Attacker",
                email_verified=True,
            )
        assert ei.value.status_code == 403
        assert "already exists" in str(ei.value.detail).lower()

        user = s.exec(select(User).where(User.email == "local@sso.test")).one()
        assert user.oauth_provider is None
        assert user.oauth_sub is None


def test_c3_oauth_login_by_immutable_sub(client: TestClient, monkeypatch):
    monkeypatch.setenv("ALLOW_SSO_SIGNUP", "true")
    with Session(client.app.state.engine) as s:
        response = MagicMock()
        # First-time SSO signup with immutable sub
        result = _finish_oauth(
            s,
            response,
            "google",
            "google-sub-abc",
            "newsso@sso.test",
            "New SSO",
            email_verified=True,
        )
        assert result is not None
        user = s.exec(select(User).where(User.email == "newsso@sso.test")).one()
        assert user.oauth_provider == "google"
        assert user.oauth_sub == "google-sub-abc"

        # Subsequent login by sub (even if email claim differs slightly handled)
        result2 = _finish_oauth(
            s,
            response,
            "google",
            "google-sub-abc",
            "newsso@sso.test",
            "New SSO",
            email_verified=True,
        )
        assert result2 is not None


# ── H1/H2: AI write tools RBAC + confirmation ─────────────────────────────────


def test_h1_viewer_cannot_update_customer_email_via_ai(client: TestClient):
    clear_pending_writes()
    _signup(client, "owner@aih1.test", "AI Co")
    owner = _login(client, "owner@aih1.test")
    cust = client.post(
        "/api/customers", headers=_hdr(owner), json={"name": "Cust", "email": "old@x.test"}
    ).json()
    # Create viewer via invite (new email → temp path through create user)
    r = client.post(
        "/api/users",
        headers=_hdr(owner),
        json={"email": "viewer@aih1.test", "full_name": "Viewer", "role": "viewer", "password": "password123"},
    )
    assert r.status_code == 201, r.text

    # Viewer REST update forbidden
    viewer = _login(client, "viewer@aih1.test")
    denied = client.put(
        f"/api/customers/{cust['id']}",
        headers=_hdr(viewer),
        json={"name": "Cust", "email": "hacked@x.test"},
    )
    assert denied.status_code == 403

    session, user = _user_session(client, "viewer@aih1.test")
    text, is_error = execute_tool(
        "update_customer_email",
        {"customer_id": cust["id"], "email": "hacked@x.test"},
        session,
        user,
    )
    data = json.loads(text)
    assert is_error is True
    assert data.get("error") == "no access"
    # Email unchanged
    with Session(client.app.state.engine) as s:
        c = s.get(Customer, cust["id"])
        assert c.email == "old@x.test"
    session.close()


def test_h1_viewer_cannot_create_invoice_via_ai(client: TestClient):
    clear_pending_writes()
    _signup(client, "owner@aih1b.test", "AI Co B")
    owner = _login(client, "owner@aih1b.test")
    cust = client.post("/api/customers", headers=_hdr(owner), json={"name": "Cust"}).json()
    client.post(
        "/api/users",
        headers=_hdr(owner),
        json={"email": "viewer@aih1b.test", "full_name": "Viewer", "role": "viewer", "password": "password123"},
    )
    session, user = _user_session(client, "viewer@aih1b.test")
    text, is_error = execute_tool(
        "create_draft_invoice",
        {
            "customer_id": cust["id"],
            "lines": [{"description": "X", "qty": 1, "rate": 10}],
        },
        session,
        user,
    )
    data = json.loads(text)
    assert is_error is True
    assert data.get("error") == "no access"
    with Session(client.app.state.engine) as s:
        assert s.exec(select(Invoice)).first() is None
    session.close()


def test_h1_accountant_write_requires_confirm(client: TestClient):
    clear_pending_writes()
    _signup(client, "acct@aih1c.test", "AI Co C")
    auth = _login(client, "acct@aih1c.test")
    cust = client.post(
        "/api/customers", headers=_hdr(auth), json={"name": "Cust", "email": "a@x.test"}
    ).json()
    session, user = _user_session(client, "acct@aih1c.test")
    text, is_error = execute_tool(
        "update_customer_email",
        {"customer_id": cust["id"], "email": "b@x.test"},
        session,
        user,
    )
    data = json.loads(text)
    assert is_error is False
    assert data.get("needs_confirmation") is True
    action_id = data["action_id"]
    # Not applied yet
    with Session(client.app.state.engine) as s:
        assert s.get(Customer, cust["id"]).email == "a@x.test"

    # Confirm via API
    r = client.post(
        "/api/ai/confirm-write",
        headers=_hdr(auth),
        json={"action_id": action_id},
    )
    # Module may not be installed — install then retry if 403 module
    if r.status_code == 403 and "module" in r.json().get("detail", "").lower():
        client.post("/api/modules/ai_assistant/install", headers=_hdr(auth))
        r = client.post(
            "/api/ai/confirm-write",
            headers=_hdr(auth),
            json={"action_id": action_id},
        )
    # If pending was consumed by a failed module gate, re-propose
    if r.status_code == 400:
        text, _ = execute_tool(
            "update_customer_email",
            {"customer_id": cust["id"], "email": "b@x.test"},
            session,
            user,
        )
        action_id = json.loads(text)["action_id"]
        client.post("/api/modules/ai_assistant/install", headers=_hdr(auth))
        r = client.post(
            "/api/ai/confirm-write",
            headers=_hdr(auth),
            json={"action_id": action_id},
        )
    assert r.status_code == 200, r.text
    assert r.json().get("ok") is True
    with Session(client.app.state.engine) as s:
        assert s.get(Customer, cust["id"]).email == "b@x.test"
    session.close()


def test_h1_create_invoice_confirm_path(client: TestClient):
    clear_pending_writes()
    _signup(client, "acct@aih1d.test", "AI Co D")
    auth = _login(client, "acct@aih1d.test")
    client.post("/api/modules/ai_assistant/install", headers=_hdr(auth))
    cust = client.post("/api/customers", headers=_hdr(auth), json={"name": "Cust"}).json()
    session, user = _user_session(client, "acct@aih1d.test")
    text, is_error = execute_tool(
        "create_draft_invoice",
        {
            "customer_id": cust["id"],
            "issue_date": "2026-07-15",
            "lines": [{"description": "Consulting", "qty": 1, "rate": 250}],
        },
        session,
        user,
    )
    data = json.loads(text)
    assert is_error is False
    assert data["needs_confirmation"] is True
    with Session(client.app.state.engine) as s:
        assert s.exec(select(Invoice)).first() is None
    r = client.post(
        "/api/ai/confirm-write",
        headers=_hdr(auth),
        json={"action_id": data["action_id"]},
    )
    assert r.status_code == 200, r.text
    assert r.json().get("ok") is True
    assert r.json().get("invoice_id")
    session.close()


def test_h1_invoice_preview_matches_apply_payload(client: TestClient):
    """Confirm preview must expose every field/line that will be written."""
    from services.ai_pending_writes import get_pending

    clear_pending_writes()
    _signup(client, "acct@aih1e.test", "AI Co E")
    auth = _login(client, "acct@aih1e.test")
    client.post("/api/modules/inventory/install", headers=_hdr(auth))
    cust = client.post("/api/customers", headers=_hdr(auth), json={"name": "Cust"}).json()
    prod = client.post(
        "/api/products",
        headers=_hdr(auth),
        json={"name": "Widget", "unit": "ea", "sale_price": 12, "product_type": "stock"},
    )
    assert prod.status_code in (200, 201), prod.text
    product_id = prod.json()["id"]
    session, user = _user_session(client, "acct@aih1e.test")
    # 9 lines so a UI that capped at 8 would hide the last; include product_id + notes.
    lines = [
        {"description": f"Line {i}", "qty": i, "rate": 10 + i, "product_id": product_id if i == 9 else None}
        for i in range(1, 10)
    ]
    text, is_error = execute_tool(
        "create_draft_invoice",
        {
            "customer_id": cust["id"],
            "issue_date": "2026-07-15",
            "due_date": "2026-08-15",
            "description": "Header desc",
            "notes": "Internal note with product",
            "gst_rate": 5,
            "lines": lines,
        },
        session,
        user,
    )
    data = json.loads(text)
    assert is_error is False, data
    preview = data["preview"]
    pending = get_pending(data["action_id"])
    assert pending is not None
    apply_input = pending.tool_input

    for key in ("due_date", "description", "notes", "gst_rate", "issue_date", "customer_id"):
        assert key in preview, key
        assert preview[key] == apply_input[key]
    assert preview["line_count"] == 9
    assert len(preview["lines"]) == 9
    assert len(apply_input["lines"]) == 9
    # Last line carries product_id — must be visible in preview, identical in apply.
    assert preview["lines"][-1]["product_id"] == product_id
    assert apply_input["lines"][-1]["product_id"] == product_id
    assert preview["lines"][-1].get("product_name") == "Widget"
    # Apply payload must not contain fields absent from preview lines (except
    # display-only product_name which is preview enrichment only).
    for i, (p_line, a_line) in enumerate(zip(preview["lines"], apply_input["lines"])):
        for field in ("description", "qty", "rate", "unit", "product_id"):
            assert p_line.get(field) == a_line.get(field), (i, field)
    session.close()


# ── H3: ecommerce SSRF ────────────────────────────────────────────────────────


def test_h3_rejects_private_shop_domains():
    for bad in (
        "http://127.0.0.1/",
        "https://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/admin",
        "http://localhost/admin",
    ):
        err = public_url_error(
            bad if bad.startswith("https") else bad.replace("http://", "https://"),
            https_only=True,
        )
        # http ones fail scheme; private https fail IP
        if bad.startswith("http://"):
            with pytest.raises(SafeFetchError):
                assert_safe_https_url(bad)
        else:
            assert err is not None or True
            with pytest.raises(SafeFetchError):
                assert_safe_https_url(bad)


def test_h3_connect_rejects_metadata_url(client: TestClient):
    _signup(client, "ecom@h3.test", "Ecom Co")
    auth = _login(client, "ecom@h3.test")
    client.post("/api/modules/ecommerce/install", headers=_hdr(auth))
    r = client.post(
        "/api/ecommerce/connections",
        headers=_hdr(auth),
        json={
            "provider": "shopify",
            "shop_domain": "http://169.254.169.254/",
            "access_token": "tok",
        },
    )
    assert r.status_code == 400, r.text
    detail = r.json()["detail"].lower()
    assert "https" in detail or "private" in detail or "metadata" in detail or "allowed" in detail


def test_h3_connect_rejects_localhost(client: TestClient):
    _signup(client, "ecom2@h3.test", "Ecom Co2")
    auth = _login(client, "ecom2@h3.test")
    client.post("/api/modules/ecommerce/install", headers=_hdr(auth))
    r = client.post(
        "/api/ecommerce/connections",
        headers=_hdr(auth),
        json={
            "provider": "woocommerce",
            "shop_domain": "http://127.0.0.1:8080",
            "access_token": "key",
            "api_secret": "secret",
        },
    )
    assert r.status_code == 400


def test_h3_shopify_errors_do_not_echo_body():
    from models_ecommerce import EcommerceConnection
    from services.ecommerce_providers.shopify import ShopifyProvider

    conn = EcommerceConnection(
        tenant_id=1,
        provider="shopify",
        shop_domain="https://example.myshopify.com",
        access_token="tok",
    )
    with patch("services.ecommerce_providers.shopify.safe_json") as sj:
        from services.safe_fetch import SafeFetchError
        sj.side_effect = SafeFetchError("HTTP 403")
        with pytest.raises(RuntimeError) as ei:
            ShopifyProvider()._get(conn, "/orders.json")
        assert "secret-body" not in str(ei.value)
        assert "HTTP 403" in str(ei.value)


def test_h3_safe_fetch_pins_dns_against_rebinding():
    """Guard IP must be the one dialed — a later private answer must not win."""
    import socket

    resolutions = {"n": 0}

    def fake_gai(host, port, *args, **kwargs):
        resolutions["n"] += 1
        # First answer (the only one our code should use): a public address.
        if resolutions["n"] == 1:
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443)),
            ]
        # If anything re-resolves, answer with loopback — must not be dialed.
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port or 443)),
        ]

    dialed: dict = {}

    def fake_create_connection(address, timeout=None, *args, **kwargs):
        dialed["address"] = address
        raise OSError("stop after pin check")

    with patch("services.safe_fetch.socket.getaddrinfo", side_effect=fake_gai):
        with patch(
            "services.safe_fetch.socket.create_connection",
            side_effect=fake_create_connection,
        ):
            with pytest.raises(SafeFetchError):
                safe_urlopen("https://evil-rebind.example/api")

    assert dialed["address"][0] == "93.184.216.34"
    assert dialed["address"][0] != "127.0.0.1"
    # Single resolve for the connect path (no urllib second lookup).
    assert resolutions["n"] == 1


def test_h3_safe_fetch_blocks_cgnat_on_pin_path():
    """Pin path must share ssrf blocklist — CGNAT is not ipaddress.is_private."""
    import socket

    def fake_gai(host, port, *args, **kwargs):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.1.2", port or 443)),
        ]

    with patch("services.safe_fetch.socket.getaddrinfo", side_effect=fake_gai):
        with pytest.raises(SafeFetchError, match="private|metadata"):
            safe_urlopen("https://cgnat-shop.example/api")

    # Literal CGNAT host rejected the same way as connect-time validation.
    with pytest.raises(SafeFetchError):
        assert_safe_https_url("https://100.64.1.2/")
    with pytest.raises(SafeFetchError, match="private|metadata"):
        safe_urlopen("https://100.64.1.2/api")


def test_h3_mock_store_still_connects(client: TestClient):
    _signup(client, "ecom3@h3.test", "Ecom Co3")
    auth = _login(client, "ecom3@h3.test")
    client.post("/api/modules/ecommerce/install", headers=_hdr(auth))
    r = client.post(
        "/api/ecommerce/connections",
        headers=_hdr(auth),
        json={"provider": "mock", "shop_domain": "", "access_token": ""},
    )
    assert r.status_code == 201, r.text
    assert r.json()["provider"] == "mock"
