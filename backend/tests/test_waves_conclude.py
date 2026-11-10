"""Wave C and D acceptance checks (#429–#432)."""
from __future__ import annotations

import hashlib
import hmac
import json

from datetime import datetime, timedelta

from sqlmodel import Session, select

from models import BillingEvent, Customer, Tenant, User, UserInvite
from services.rls_catalog import tables_with_tenant_id


def _signup(client, email: str) -> dict:
    r = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "password123",
            "full_name": "Owner",
            "company_name": email.split("@")[0],
            "business_model": "simple",
        },
    )
    assert r.status_code == 200, r.text
    tok = client.post("/api/auth/login", data={"username": email, "password": "password123"})
    assert tok.status_code == 200, tok.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {tok.json()['access_token']}"}


def _session(client) -> Session:
    return Session(client.app.state.engine)


def test_production_signup_is_closed(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("SIGNUP_ENABLED", raising=False)
    r = client.post(
        "/api/auth/signup",
        json={
            "email": "new@co.test",
            "password": "password123",
            "full_name": "A",
            "company_name": "Co",
            "business_model": "simple",
        },
    )
    assert r.status_code == 403
    assert "disabled" in r.json()["detail"].lower()


def test_production_signup_refuses_without_preflight(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SIGNUP_ENABLED", "true")
    r = client.post(
        "/api/auth/signup",
        json={
            "email": "open@co.test",
            "password": "password123",
            "full_name": "A",
            "company_name": "Co",
            "business_model": "simple",
        },
    )
    assert r.status_code == 403
    assert "Turnstile" in r.json()["detail"]


def test_healthcare_is_404_when_disabled(client, monkeypatch):
    auth = _signup(client, "hc-off@co.test")
    monkeypatch.setenv("DISABLED_MODULES", "healthcare")
    r = client.get("/api/healthcare/patients", headers=auth)
    assert r.status_code == 404
    r = client.get("/api/v1/healthcare/patients", headers=auth)
    assert r.status_code == 404
    installed = client.post("/api/modules/healthcare/install", headers=auth)
    assert installed.status_code == 404


def test_accept_invite_requires_existing_password(client):
    _signup(client, "invite-owner@co.test")
    _signup(client, "invite-existing@co.test")
    with _session(client) as s:
        owner = s.exec(select(User).where(User.email == "invite-owner@co.test")).one()
        token = "invite-token-existing"
        s.add(UserInvite(
            tenant_id=owner.tenant_id,
            email="invite-existing@co.test",
            role="accountant",
            token=token,
            invited_by_id=owner.id,
            expires_at=datetime.utcnow() + timedelta(days=2),
        ))
        s.commit()
        owner_tenant = owner.tenant_id
    bad = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "wrong-password", "full_name": "X"},
    )
    assert bad.status_code == 401
    with _session(client) as s:
        user = s.exec(select(User).where(User.email == "invite-existing@co.test")).one()
        assert user.tenant_id != owner_tenant
    good = client.post(
        "/api/auth/accept-invite",
        json={"token": token, "password": "password123", "full_name": "X"},
    )
    assert good.status_code == 200, good.text


def test_refresh_rotation_and_reuse(client, monkeypatch):
    monkeypatch.setenv("REFRESH_TOKENS_ENABLED", "true")
    client.post(
        "/api/auth/signup",
        json={
            "email": "refresh@co.test",
            "password": "password123",
            "full_name": "R",
            "company_name": "R",
            "business_model": "simple",
        },
    )
    login = client.post(
        "/api/auth/login",
        data={"username": "refresh@co.test", "password": "password123"},
        headers={"X-EB-Client": "native"},
    )
    assert login.status_code == 200, login.text
    raw = login.json()["refresh_token"]
    client.cookies.clear()
    rotated = client.post("/api/auth/refresh", json={"refresh_token": raw})
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["refresh_token"] != raw
    reused = client.post("/api/auth/refresh", json={"refresh_token": raw})
    assert reused.status_code == 401


def test_export_and_balanced_import(client, monkeypatch):
    auth = _signup(client, "export@co.test")
    client.post("/api/customers", headers=auth, json={"name": "Kept"})
    exported = client.get("/api/account/export", headers=auth)
    assert exported.status_code == 200
    assert exported.json()["customers"][0]["name"] == "Kept"

    monkeypatch.setenv("OPS_ADMIN_EMAILS", "export@co.test")
    dry = client.post(
        "/api/ops/imports",
        headers=auth,
        json={
            "company_name": "Imported Mill",
            "dry_run": True,
            "payload": {
                "customers": [{"id": 1, "name": "From desktop"}],
                "journal": [
                    {"debit": "10.00", "credit": "0"},
                    {"debit": "0", "credit": "10.00"},
                ],
            },
        },
    )
    assert dry.status_code == 200, dry.text
    assert dry.json()["dry_run"] is True
    assert "tenant_id" not in dry.json()

    bad = client.post(
        "/api/ops/imports",
        headers=auth,
        json={
            "company_name": "Bad",
            "payload": {"journal": [{"debit": "5", "credit": "0"}]},
        },
    )
    assert bad.status_code == 400

    monkeypatch.setenv("DISABLED_MODULES", "healthcare")
    refused = client.post(
        "/api/ops/imports",
        headers=auth,
        json={"company_name": "Hospital", "payload": {"hc_patient": [{"id": 1}]}},
    )
    assert refused.status_code == 400


def test_ops_provision_returns_invite_without_smtp(client, monkeypatch):
    auth = _signup(client, "ops@co.test")
    monkeypatch.setenv("OPS_ADMIN_EMAILS", "ops@co.test")
    r = client.post(
        "/api/ops/tenants",
        headers=auth,
        json={
            "company_name": "Pilot Mill",
            "owner_email": "mill-owner@co.test",
            "business_model": "manufacturing",
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert "accept-invite?token=" in body["invite_url"]
    with _session(client) as s:
        invite = s.exec(select(UserInvite).where(UserInvite.token == body["token"])).one()
        assert invite.role == "owner"
        assert s.get(Tenant, body["tenant_id"]) is not None


def test_paddle_webhook_is_idempotent(client, monkeypatch):
    auth = _signup(client, "paddle@co.test")
    with _session(client) as s:
        user = s.exec(select(User).where(User.email == "paddle@co.test")).one()
        tenant_id = user.tenant_id
    monkeypatch.delenv("PADDLE_WEBHOOK_SECRET", raising=False)
    event = {
        "event_id": "evt_1",
        "event_type": "subscription.created",
        "data": {"custom_data": {"tenant_id": str(tenant_id), "plan": "pro"}},
    }
    raw = json.dumps(event).encode()
    first = client.post("/api/paddle/webhook", content=raw, headers={"content-type": "application/json"})
    second = client.post("/api/paddle/webhook", content=raw, headers={"content-type": "application/json"})
    assert first.status_code == 200, first.text
    assert second.json()["duplicate"] is True
    with _session(client) as s:
        tenant = s.get(Tenant, tenant_id)
        assert tenant.plan == "pro"
        assert s.exec(select(BillingEvent).where(BillingEvent.event_id == "evt_1")).one()
    secret = "paddle-test-secret"
    monkeypatch.setenv("PADDLE_WEBHOOK_SECRET", secret)
    signed = json.dumps({**event, "event_id": "evt_2"}).encode()
    digest = hmac.new(secret.encode(), b"10:" + signed, hashlib.sha256).hexdigest()
    ok = client.post(
        "/api/paddle/webhook",
        content=signed,
        headers={"content-type": "application/json", "paddle-signature": f"ts=10;h1={digest}"},
    )
    assert ok.status_code == 200, ok.text
    bad = client.post(
        "/api/paddle/webhook",
        content=signed,
        headers={"content-type": "application/json", "paddle-signature": "ts=10;h1=dead"},
    )
    assert bad.status_code == 400
    assert auth["Authorization"].startswith("Bearer ")


def test_checkout_without_rails_is_offline_in_dev(client):
    auth = _signup(client, "bill@co.test")
    r = client.post("/api/billing/checkout", headers=auth, json={"plan": "starter"})
    assert r.status_code == 200
    assert r.json()["mode"] == "offline"


def test_checkout_production_without_paddle_or_stripe_is_503(client, monkeypatch):
    auth = _signup(client, "bill-prod@co.test")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REQUIRE_OWNER_TOTP", "false")
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("PADDLE_API_KEY", raising=False)
    monkeypatch.delenv("PADDLE_CLIENT_TOKEN", raising=False)
    r = client.post("/api/billing/checkout", headers=auth, json={"plan": "starter"})
    assert r.status_code == 503
    with _session(client) as s:
        user = s.exec(select(User).where(User.email == "bill-prod@co.test")).one()
        assert s.get(Tenant, user.tenant_id).plan == "free"


def test_rls_catalogue_covers_customer(client):
    names = tables_with_tenant_id()
    assert "customer" in names
    assert "invoice" in names
    assert client.get("/api/health/live").status_code == 200


def test_deletion_request_does_not_purge(client, monkeypatch):
    auth = _signup(client, "delete@co.test")
    client.post("/api/customers", headers=auth, json={"name": "Still here"})
    r = client.post("/api/account/deletion-request", headers=auth)
    assert r.status_code == 200, r.text
    assert "30-day" in r.json()["message"]
    monkeypatch.setenv("OPS_ADMIN_EMAILS", "delete@co.test")
    monkeypatch.delenv("PURGE_TENANTS", raising=False)
    with _session(client) as s:
        tenant_id = s.exec(select(User).where(User.email == "delete@co.test")).one().tenant_id
    purged = client.post(f"/api/ops/tenants/{tenant_id}/purge", headers=auth)
    assert purged.status_code == 403
    with _session(client) as s:
        assert s.exec(select(Customer).where(Customer.name == "Still here")).first() is not None
