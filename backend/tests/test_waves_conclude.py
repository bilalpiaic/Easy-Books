"""Wave C and D acceptance checks (#429–#432)."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from decimal import Decimal

from datetime import datetime, timedelta

from sqlmodel import Session, select

from models import BillingEvent, Customer, Invoice, JournalEntry, PaddleCheckout, Tenant, User, UserInvite, utc_now
from services.rls_catalog import tables_with_tenant_id
from services.tenant_portability import payload_from_sqlite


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


def test_mill_sqlite_import_matches_books_without_id_collision(client, monkeypatch, tmp_path):
    auth = _signup(client, "mill-import@co.test")
    created = client.post("/api/customers", headers=auth, json={"name": "Already here"})
    assert created.status_code == 201, created.text
    existing_id = created.json()["id"]

    db_path = tmp_path / "mill.db"
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE customer (id INTEGER PRIMARY KEY, name TEXT, email TEXT);
        CREATE TABLE invoice (
            id INTEGER PRIMARY KEY, number TEXT, customer_id INTEGER,
            issue_date TEXT, due_date TEXT, total TEXT, status TEXT, description TEXT
        );
        CREATE TABLE journal (
            id INTEGER PRIMARY KEY, jv_number TEXT, date TEXT, description TEXT,
            account_code TEXT, debit TEXT, credit TEXT
        );
        INSERT INTO customer VALUES (1, 'Mill Buyer', 'buyer@mill.test');
        INSERT INTO invoice VALUES (
            7, 'SL-2026-1', 1, '2026-03-01', '2026-03-31', '1000.00', 'posted', 'Yarn'
        );
        INSERT INTO journal VALUES
            (1, 'SL-1', '2026-03-01', 'Yarn sale', '1100', '1000.00', '0'),
            (2, 'SL-1', '2026-03-01', 'Yarn sale', '4000', '0', '1000.00');
        """
    )
    con.commit()
    con.close()

    monkeypatch.setenv("OPS_ADMIN_EMAILS", "mill-import@co.test")
    imported = client.post(
        "/api/ops/imports",
        headers=auth,
        json={
            "company_name": "Imported Mill",
            "business_model": "manufacturing",
            "dry_run": False,
            "payload": payload_from_sqlite(str(db_path)),
        },
    )
    assert imported.status_code == 200, imported.text
    body = imported.json()
    assert body["invoices"] == 1
    assert Decimal(body["trial_balance"]["debit"]) == Decimal("1000.00")
    assert Decimal(body["trial_balance"]["credit"]) == Decimal("1000.00")
    new_customer_id = int(body["customer_id_map"]["1"])
    assert new_customer_id != existing_id
    tenant_id = body["tenant_id"]
    with _session(client) as s:
        invoices = s.exec(select(Invoice).where(Invoice.tenant_id == tenant_id)).all()
        assert len(invoices) == 1
        assert invoices[0].number == "SL-2026-1"
        assert invoices[0].customer_id == new_customer_id
        buyer = s.get(Customer, new_customer_id)
        assert buyer is not None and buyer.tenant_id == tenant_id
        assert buyer.name == "Mill Buyer"
        still = s.get(Customer, existing_id)
        assert still is not None and still.name == "Already here" and still.tenant_id != tenant_id
        lines = s.exec(select(JournalEntry).where(JournalEntry.tenant_id == tenant_id)).all()
        debit = sum((line.debit for line in lines), Decimal("0"))
        credit = sum((line.credit for line in lines), Decimal("0"))
        assert debit == credit == Decimal("1000.00")
        assert all(line.tenant_id == tenant_id for line in lines)


def test_suspended_tenant_cannot_post_an_invoice(client):
    auth = _signup(client, "suspended@co.test")
    with _session(client) as s:
        user = s.exec(select(User).where(User.email == "suspended@co.test")).one()
        tenant = s.get(Tenant, user.tenant_id)
        tenant.is_suspended = True
        s.add(tenant)
        s.commit()
    refused = client.post("/api/invoices", headers=auth, json={"customer_name": "X"})
    assert refused.status_code == 402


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


def _paddle_prices(monkeypatch):
    monkeypatch.setenv("PADDLE_CLIENT_TOKEN", "test_token")
    monkeypatch.setenv("PADDLE_PRICE_STARTER", "pri_starter")
    monkeypatch.setenv("PADDLE_PRICE_PRO", "pri_pro")
    monkeypatch.setenv("PADDLE_PRICE_ENTERPRISE", "pri_enterprise")
    monkeypatch.delenv("PADDLE_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)


def _post_paddle(client, event: dict):
    return client.post(
        "/api/paddle/webhook",
        content=json.dumps(event).encode(),
        headers={"content-type": "application/json"},
    )


def _checkout_ref(client, auth, plan: str) -> str:
    started = client.post("/api/billing/checkout", headers=auth, json={"plan": plan})
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["mode"] == "paddle"
    assert body["environment"] == "sandbox"
    assert set(body["custom_data"]) == {"checkout_ref"}
    return body["custom_data"]["checkout_ref"]


def test_paddle_webhook_trusts_the_paid_price_only(client, monkeypatch):
    auth = _signup(client, "paddle@co.test")
    other = _signup(client, "other@co.test")
    assert other["Authorization"].startswith("Bearer ")
    with _session(client) as s:
        buyer_id = s.exec(select(User).where(User.email == "paddle@co.test")).one().tenant_id
        other_id = s.exec(select(User).where(User.email == "other@co.test")).one().tenant_id
    _paddle_prices(monkeypatch)
    ref = _checkout_ref(client, auth, "pro")

    named_only = _post_paddle(client, {
        "event_id": "evt_named",
        "event_type": "subscription.created",
        "data": {"custom_data": {"tenant_id": str(buyer_id), "plan": "pro"}},
    })
    assert named_only.status_code == 200, named_only.text
    assert named_only.json()["applied"] is False

    cheap = _post_paddle(client, {
        "event_id": "evt_cheap",
        "event_type": "subscription.created",
        "data": {
            "id": "sub_cheap",
            "custom_data": {
                "checkout_ref": ref,
                "tenant_id": str(other_id),
                "plan": "enterprise",
            },
            "items": [{"price": {"id": "pri_starter"}}],
        },
    })
    assert cheap.status_code == 200, cheap.text
    assert cheap.json()["applied"] is False

    mixed = _post_paddle(client, {
        "event_id": "evt_mixed",
        "event_type": "transaction.completed",
        "data": {
            "custom_data": {"checkout_ref": ref},
            "items": [{"price": {"id": "pri_starter"}}, {"price": {"id": "pri_pro"}}],
        },
    })
    assert mixed.json()["applied"] is False
    with _session(client) as s:
        assert s.get(Tenant, buyer_id).plan == "free"
        assert s.get(Tenant, other_id).plan == "free"

    paid = {
        "event_id": "evt_paid",
        "event_type": "subscription.created",
        "data": {
            "id": "sub_paid",
            "custom_data": {
                "checkout_ref": ref,
                "tenant_id": str(other_id),
                "plan": "enterprise",
            },
            "items": [{"price": {"id": "pri_pro"}}],
        },
    }
    first = _post_paddle(client, paid)
    second = _post_paddle(client, paid)
    assert first.status_code == 200, first.text
    assert first.json()["applied"] is True
    assert second.json()["duplicate"] is True
    with _session(client) as s:
        buyer = s.get(Tenant, buyer_id)
        assert buyer.plan == "pro"
        assert buyer.max_users == 15
        assert buyer.max_documents == 5000
        assert buyer.subscription_status == "active"
        assert buyer.is_suspended is False
        assert s.get(Tenant, other_id).plan == "free"
        row = s.exec(select(PaddleCheckout).where(PaddleCheckout.checkout_ref == ref)).one()
        assert row.tenant_id == buyer_id
        assert row.paddle_subscription_id == "sub_paid"
        assert row.status == "fulfilled"

    rebound = _post_paddle(client, {
        "event_id": "evt_rebind",
        "event_type": "subscription.created",
        "data": {
            "id": "sub_attacker",
            "custom_data": {"checkout_ref": ref, "tenant_id": str(other_id), "plan": "enterprise"},
            "items": [{"price": {"id": "pri_pro"}}],
        },
    })
    assert rebound.json()["applied"] is False

    stranger_cancel = _post_paddle(client, {
        "event_id": "evt_stranger_cancel",
        "event_type": "subscription.canceled",
        "data": {"id": "sub_attacker", "custom_data": {"tenant_id": str(buyer_id), "plan": "pro"}},
    })
    assert stranger_cancel.json()["applied"] is False
    with _session(client) as s:
        assert s.get(Tenant, buyer_id).is_suspended is False
        assert s.get(Tenant, other_id).is_suspended is False

    downgraded = _post_paddle(client, {
        "event_id": "evt_downgrade",
        "event_type": "subscription.updated",
        "data": {
            "id": "sub_paid",
            "custom_data": {"plan": "enterprise", "tenant_id": str(other_id)},
            "items": [{"price": {"id": "pri_starter"}}],
        },
    })
    assert downgraded.json()["applied"] is True
    with _session(client) as s:
        buyer = s.get(Tenant, buyer_id)
        assert buyer.plan == "starter"
        assert buyer.max_users == 5
        assert s.get(Tenant, other_id).plan == "free"

    secret = "paddle-test-secret"
    monkeypatch.setenv("PADDLE_WEBHOOK_SECRET", secret)
    failed = {
        "event_id": "evt_failed",
        "event_type": "transaction.payment_failed",
        "data": {
            "subscription_id": "sub_paid",
            "custom_data": {"tenant_id": str(other_id)},
        },
    }
    signed = json.dumps(failed).encode()
    digest = hmac.new(secret.encode(), b"10:" + signed, hashlib.sha256).hexdigest()
    ok = client.post(
        "/api/paddle/webhook",
        content=signed,
        headers={"content-type": "application/json", "paddle-signature": f"ts=10;h1={digest}"},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["applied"] is True
    bad = client.post(
        "/api/paddle/webhook",
        content=signed,
        headers={"content-type": "application/json", "paddle-signature": "ts=10;h1=dead"},
    )
    assert bad.status_code == 400
    with _session(client) as s:
        assert s.get(Tenant, buyer_id).subscription_status == "past_due"
        assert s.get(Tenant, other_id).subscription_status is None

    monkeypatch.delenv("PADDLE_WEBHOOK_SECRET", raising=False)
    canceled = _post_paddle(client, {
        "event_id": "evt_cancel",
        "event_type": "subscription.canceled",
        "data": {"custom_data": {"tenant_id": str(other_id), "checkout_ref": ref, "plan": "pro"}},
    })
    assert canceled.json()["applied"] is False
    with _session(client) as s:
        assert s.get(Tenant, buyer_id).is_suspended is False
        assert s.get(Tenant, other_id).is_suspended is False
    canceled = _post_paddle(client, {
        "event_id": "evt_cancel_real",
        "event_type": "subscription.canceled",
        "data": {"id": "sub_paid", "custom_data": {"tenant_id": str(other_id)}},
    })
    assert canceled.json()["applied"] is True
    with _session(client) as s:
        buyer = s.get(Tenant, buyer_id)
        assert buyer.plan == "starter"
        assert buyer.is_suspended is True
        assert buyer.subscription_status == "canceled"
        assert s.get(Tenant, other_id).is_suspended is False


def test_paid_plan_ignores_the_client_name(monkeypatch):
    from services.paddle_billing import paid_plan

    monkeypatch.setenv("PADDLE_PRICE_STARTER", "pri_same")
    monkeypatch.setenv("PADDLE_PRICE_PRO", "pri_same")
    monkeypatch.setenv("PADDLE_PRICE_ENTERPRISE", "pri_enterprise")
    assert paid_plan({
        "custom_data": {"plan": "enterprise"},
        "items": [{"price": {"id": "pri_same"}}],
    }) is None
    assert paid_plan({
        "custom_data": {"plan": "starter", "tenant_id": "9"},
        "items": [{"price": {"id": "pri_enterprise"}}],
    }) == "enterprise"


def test_paddle_checkout_expires(client, monkeypatch):
    auth = _signup(client, "stale@co.test")
    with _session(client) as s:
        tenant_id = s.exec(select(User).where(User.email == "stale@co.test")).one().tenant_id
    _paddle_prices(monkeypatch)
    ref = _checkout_ref(client, auth, "pro")
    with _session(client) as s:
        row = s.exec(select(PaddleCheckout).where(PaddleCheckout.checkout_ref == ref)).one()
        row.expires_at = utc_now() - timedelta(minutes=1)
        s.add(row)
        s.commit()
    stale = _post_paddle(client, {
        "event_id": "evt_stale",
        "event_type": "transaction.completed",
        "data": {
            "subscription_id": "sub_stale",
            "custom_data": {"checkout_ref": ref, "plan": "enterprise"},
            "items": [{"price": {"id": "pri_pro"}}],
        },
    })
    assert stale.json()["applied"] is False
    with _session(client) as s:
        assert s.get(Tenant, tenant_id).plan == "free"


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
