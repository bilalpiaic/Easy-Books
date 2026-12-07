"""
FastAPI app bootstrap.

Everything that used to live in one 2,100-line file now lives in `routers/`
and `services/`. This file's only job is:
  - Create the FastAPI app + CORS
  - Run schema setup on startup (P1 / Alembic will replace this)
  - Wire up each domain router

Per-domain logic, DTOs, and helpers belong in their respective router module.
"""
import asyncio
import contextlib
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from db import create_db_and_tables
from services.app_runtime import allow_create_all_bootstrap, run_in_process_schedulers
from routers import (
    accounts, admin, advances, aging, alerts, analytic_accounts, analytic_dimensions, api_keys, assets, attachments,
    audit, auth, backup, bank_accounts, bank_imports, bills, bom, budgets, pos, ecommerce,
    comparatives, credit_notes, dashboard_layout, dashboard_ops, customers, debit_notes, deferred_revenue, exchange_rates, gate_inward, gate_outward, grn,
    imports, invoices, manufacturing_reports, modules, payment_terms, payments, periods,
    product_categories, production_orders, products, purchase_demands, purchase_orders, purchase_reports, quotations, rate_plans,
    reconciliations, recurring, report_builder, reports, settings, scrap_reasons, stock_locations, stock_transfers, pick_lists, store_issues, store_reports,
    subledger, tax_codes, telecom, telecom_reports, transactions, users, vendors,
    permissions, commissions, promo_rules, payroll, attendance, leave, expense_claims, system_update,
    search, ai_chat, webhooks, tasks, health, files,
    billing, portal, approvals, bank_feeds, agent_ext, inventory_depth,
    consolidation, leases, contract_assets, intercompany, india_gst,
    practice, custom_fields, form_schema, print_templates, ops_tenants,
    paddle, account_data,
    compliance, devices,
    license as license_api,
    security_public,
)
from routers.pra import pra_router
from routers.uae_einvoice import uae_router
from routers.zatca import zatca_router
from routers.peppol import peppol_router
from routers.uk_mtd import uk_mtd_router
from routers.my_invois import my_invois_router
from routers import marketplace
from routers import healthcare, healthcare_reports, healthcare_dialysis
from routers import weaving, weaving_reports, weaving_calculators
from routers import weighbridge
from routers import plc
from routers import spinning, spinning_reports, spinning_calculators
from routers import textile_processing, textile_processing_reports
# Side-effect import: registers TOTP/OAuth routes on auth.router (#118)
import routers.auth_security  # noqa: F401
from services.csrf import CsrfMiddleware
from services.frontend_origin import parse_frontend_origins
from services.idempotency import IdempotencyMiddleware
from services.rate_limit import RateLimitMiddleware
from services.request_hardening import RequestHardeningMiddleware


def _run_overdue_sweep_once() -> None:
    """Sync, blocking — called via asyncio.to_thread so it never stalls the
    event loop. Imports db lazily so it always sees the current db.engine
    (tests monkeypatch it, though the scheduler never runs under TestClient
    since lifespan only fires for `with TestClient(app) as c:` usage, which
    no test in this repo uses)."""
    from services.cluster_jobs import run_overdue_sweep_once
    run_overdue_sweep_once()


async def _overdue_scheduler_loop() -> None:
    """Runs once at startup, then every OVERDUE_SWEEP_INTERVAL_HOURS (default
    24). Both steps are cross-tenant and idempotent per tick — see
    services/overdue.py for the per-tenant reminder throttle."""
    interval_seconds = float(os.environ.get("OVERDUE_SWEEP_INTERVAL_HOURS", "24")) * 3600
    while True:
        try:
            await asyncio.to_thread(_run_overdue_sweep_once)
        except Exception:
            import traceback
            traceback.print_exc()
        await asyncio.sleep(interval_seconds)


def _run_revoked_token_prune_once() -> None:
    """Housekeeping (#425) — revoked tokens plus idempotency / login / DLQ."""
    from services.cluster_jobs import run_housekeeping_once
    run_housekeeping_once()


def _run_webhook_drain_once() -> int:
    """Sync, blocking — via asyncio.to_thread. Lazy db import for the same
    reason as _run_overdue_sweep_once."""
    from services.cluster_jobs import run_webhook_drain_once
    return run_webhook_drain_once()


async def _webhook_delivery_loop() -> None:
    """Drains the WebhookDelivery outbox (#114): woken instantly by emit()
    via a threadsafe Event, with a POLL_SECONDS fallback tick that picks up
    retry-due rows and anything queued outside this process. Loops while
    a batch came back full, so bursts drain without waiting for the next
    wake."""
    from services import events as _events
    wake = asyncio.Event()
    _events.register_wake(asyncio.get_running_loop(), wake)
    while True:
        try:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=_events.POLL_SECONDS)
            wake.clear()
            await asyncio.sleep(1)     # let the emitting request commit first
            while await asyncio.to_thread(_run_webhook_drain_once) >= _events.BATCH_SIZE:
                pass
        except asyncio.CancelledError:
            raise
        except Exception:
            import traceback
            traceback.print_exc()
            await asyncio.sleep(5)


async def _revoked_token_prune_loop() -> None:
    """Once at startup, then every 6 hours — tokens live 24h, so pruning
    lags expiry by at most a quarter of a token's lifetime, keeping the
    denylist bounded at roughly one day's worth of logouts."""
    while True:
        try:
            await asyncio.to_thread(_run_revoked_token_prune_once)
        except Exception:
            import traceback
            traceback.print_exc()
        await asyncio.sleep(6 * 3600)


def _run_bank_sync_once() -> None:
    """Pull-only bank feed sync (#301). EU/UK Open Banking has no bank-side
    webhooks — schedule + on-demand sync are the real path. Lazy db import
    matches the overdue sweep pattern."""
    from services.cluster_jobs import run_bank_sync_once
    run_bank_sync_once()


async def _bank_sync_scheduler_loop() -> None:
    """Once at startup, then every BANK_SYNC_INTERVAL_HOURS (default 24)."""
    interval_seconds = float(os.environ.get("BANK_SYNC_INTERVAL_HOURS", "24")) * 3600
    while True:
        try:
            await asyncio.to_thread(_run_bank_sync_once)
        except Exception:
            import traceback
            traceback.print_exc()
        await asyncio.sleep(interval_seconds)


def _env_flag(name: str, default: str = "true") -> bool:
    return os.environ.get(name, default).lower() not in ("0", "false", "no", "off")


async def _instance_lock_heartbeat() -> None:
    """Keep `.instance.lock` mtime fresh so a crashed peer expires, not us."""
    from local_config import refresh_instance_lock
    while True:
        await asyncio.sleep(60)
        try:
            refresh_instance_lock()
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # `lifespan` replaces the deprecated @app.on_event("startup") hook.
    # Local/dev SQLite: SQLModel create_all so a fresh checkout boots.
    # Production SaaS must set SCHEMA_BOOTSTRAP=alembic and run migrations
    # from the migrate role — create_all is fail-closed (#424).
    if allow_create_all_bootstrap():
        create_db_and_tables()
        from services.rls import apply_enforce_if_configured
        apply_enforce_if_configured()
    else:
        # Vercel has no APP_ROLE=migrate replica; upgrade Neon on cold start.
        from services.schema_migrate import maybe_auto_upgrade
        maybe_auto_upgrade()

    from local_config import (
        acquire_instance_lock,
        instance_lock_enabled,
        release_instance_lock,
    )

    locked = False
    if instance_lock_enabled():
        acquire_instance_lock()
        locked = True

    # On Vercel, long-lived asyncio loops do nothing useful (the function
    # freezes between requests). APP_ROLE=api and REDIS_URL both default
    # them off so three replicas do not send 3× reminder email (#425).
    # Desktop without Redis still runs these in-process.
    _bg_default = "true" if run_in_process_schedulers() else "false"
    tasks = []
    if locked:
        tasks.append(asyncio.create_task(_instance_lock_heartbeat()))
    if _env_flag("OVERDUE_SWEEP_ENABLED", _bg_default):
        tasks.append(asyncio.create_task(_overdue_scheduler_loop()))
    if _env_flag("REVOKED_TOKEN_PRUNE_ENABLED", _bg_default):
        tasks.append(asyncio.create_task(_revoked_token_prune_loop()))
    if _env_flag("WEBHOOKS_ENABLED", _bg_default):
        tasks.append(asyncio.create_task(_webhook_delivery_loop()))
    # Bank feeds: pull-only schedule (#301). Off on Vercel unless explicitly enabled.
    if _env_flag("BANK_SYNC_ENABLED", _bg_default):
        tasks.append(asyncio.create_task(_bank_sync_scheduler_loop()))

    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if locked:
            release_instance_lock()


app = FastAPI(title="Easy-Books API", lifespan=lifespan)

# Middleware ordering (Starlette wraps in reverse-add order — last added
# runs first on the request path):
#   rate limit → request hardening (body/query/page-size) → CSRF → idempotency → CORS
# Rate limit is outermost so oversize 413s still consume the anon/auth bucket
# (otherwise chunked oversize POSTs could burn CPU buffering with no 429).
app.add_middleware(IdempotencyMiddleware)
app.add_middleware(CsrfMiddleware)
app.add_middleware(RequestHardeningMiddleware)
app.add_middleware(RateLimitMiddleware)

_allowed_origins = parse_frontend_origins()
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-CSRF-Token", "Idempotency-Key"],
)


def _cors_json(request: Request, status_code: int, content: dict) -> JSONResponse:
    """CORSMiddleware sits inside @app.middleware('http') + ServerErrorMiddleware,
    so unhandled 500s never get Access-Control-Allow-Origin. The browser then
    reports Failed to fetch and the UI shows a fake 'Can't reach the API'."""
    response = JSONResponse(content, status_code=status_code)
    origin = request.headers.get("origin")
    if origin and origin in _allowed_origins:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Vary"] = "Origin"
    return response


def _unwrap_exc(exc: BaseException) -> BaseException:
    while isinstance(exc, BaseExceptionGroup) and getattr(exc, "exceptions", None):
        exc = exc.exceptions[0]
    return exc


def _response_for_unhandled(request: Request, exc: BaseException) -> JSONResponse:
    from sqlalchemy.exc import ProgrammingError

    inner = _unwrap_exc(exc)
    if isinstance(inner, ProgrammingError):
        text = str(getattr(inner, "orig", None) or inner)
        if "does not exist" in text or "UndefinedColumn" in text:
            return _cors_json(
                request,
                503,
                {
                    "detail": (
                        "The database schema is behind this app version. "
                        "An owner can run POST /api/system/schema-upgrade, "
                        "or set DATABASE_URL_DIRECT and redeploy so cold start "
                        "can finish alembic upgrade head."
                    )
                },
            )
        return _cors_json(request, 500, {"detail": "Database error"})
    import traceback
    traceback.print_exc()
    return _cors_json(request, 500, {"detail": "Internal server error"})


class _CatchAllASGIMiddleware:
    """Starlette ``BaseHTTPMiddleware`` wraps failures in ``ExceptionGroup``
    (a ``BaseException``), which ``ServerErrorMiddleware`` does not catch.
    Vercel then returns a CORS-less 500 and the SPA shows 'Can't reach the API'."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
                raise
            request = Request(scope, receive)
            response = _response_for_unhandled(request, exc)
            await response(scope, receive, send)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    return _response_for_unhandled(request, exc)


def _standalone_trial_path_allowed(path: str) -> bool:
    if path in ("/docs", "/openapi.json", "/redoc"):
        return True
    if path.startswith("/api/health") or path.startswith("/api/v1/health"):
        return True
    if path.startswith("/api/version") or path.startswith("/api/v1/version"):
        return True
    if path.startswith("/api/license") or path.startswith("/api/v1/license"):
        return True
    return path.rstrip("/").endswith("/auth/oauth/providers")


@app.middleware("http")
async def check_standalone_trial_lock(request: Request, call_next):
    """After the 15-day premises trial, refuse every API except status/health.

    The install folder and data dir are left on disk; only the running copy
    is locked. A signed license in the books data dir, or EB_SKIP_DEMO_TRIAL=true,
    unlocks the copy.
    """
    if request.method == "OPTIONS":
        return await call_next(request)
    path = request.url.path
    if _standalone_trial_path_allowed(path):
        return await call_next(request)
    from services.standalone_trial import install_locked, trial_expired_detail

    if install_locked():
        return _cors_json(
            request,
            403,
            {
                "detail": trial_expired_detail(),
                "code": "standalone_trial_expired",
            },
        )
    return await call_next(request)


@app.middleware("http")
async def check_tenant_suspension(request, call_next):
    """Suspended tenants get 402 on accounting routes (#119)."""
    path = request.url.path
    allow = (
        path.startswith("/api/auth")
        or path.startswith("/api/billing")
        or path.startswith("/api/stripe")
        or path.startswith("/api/health")
        or path.startswith("/api/version")
        or path.startswith("/api/portal")
        or path == "/docs"
        or path == "/openapi.json"
    )
    if allow or request.method == "OPTIONS":
        return await call_next(request)
    # Best-effort: decode JWT without full auth dependency
    auth = request.headers.get("authorization") or ""
    token = auth[7:] if auth.lower().startswith("bearer ") else request.cookies.get("eb_access")
    if token:
        try:
            from jose import jwt as _jwt
            from auth import SECRET_KEY, ALGORITHM
            from db import engine
            from sqlmodel import Session
            from models import Tenant
            payload = _jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            tid = payload.get("tenant_id")
            if tid is not None:
                with Session(engine) as s:
                    t = s.get(Tenant, tid)
                    if t and t.is_suspended:
                        from fastapi.responses import JSONResponse
                        return JSONResponse(
                            {"error": "Account suspended", "code": "tenant_suspended"},
                            status_code=402,
                        )
        except Exception:
            pass
    return await call_next(request)


@app.middleware("http")
async def check_owner_totp_setup(request, call_next):
    """Owners must enroll TOTP before mutating APIs (#118 remainder)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return await call_next(request)
    path = request.url.path
    if (
        path.startswith("/api/auth")
        or path.startswith("/api/health")
        or path.startswith("/api/version")
        or path.startswith("/api/stripe")
        or path == "/docs"
        or path == "/openapi.json"
    ):
        return await call_next(request)
    auth = request.headers.get("authorization") or ""
    token = auth[7:] if auth.lower().startswith("bearer ") else request.cookies.get("eb_access")
    if token:
        try:
            from jose import jwt as _jwt
            from auth import SECRET_KEY, ALGORITHM
            from db import engine
            from sqlmodel import Session, select
            from models import User
            from services.security_policy import owner_must_setup_totp
            payload = _jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            if payload.get("totp_pending"):
                return await call_next(request)
            email = payload.get("sub")
            if email:
                with Session(engine) as s:
                    user = s.exec(select(User).where(User.email == email)).first()
                    if user and owner_must_setup_totp(user):
                        from fastapi.responses import JSONResponse
                        return JSONResponse(
                            {
                                "error": "Owner must enable authenticator 2FA before continuing.",
                                "code": "totp_setup_required",
                            },
                            status_code=403,
                        )
        except Exception:
            pass
    return await call_next(request)


# Outermost user middleware so ExceptionGroup from BaseHTTPMiddleware
# becomes a CORS-bearing JSON 500/503 instead of a naked ASGI crash.
app.add_middleware(_CatchAllASGIMiddleware)


# Routers are listed roughly in the order the UI exercises them so the
# /docs page renders predictably. Each router is mounted twice: at its
# original /api/* path (legacy) and at /api/v1/* (versioned). Future
# breaking changes ship under /api/v2/ without disturbing the legacy
# surface.
_ROUTERS = [
    auth.router, api_keys.router, settings.router, modules.router, accounts.router, customers.router,
    vendors.router, products.router, product_categories.router, aging.router, invoices.router, bills.router,
    report_builder.router,
    payments.router, payment_terms.router, bank_accounts.router,
    reconciliations.router, periods.router, audit.router, webhooks.router,
    transactions.router, reports.router, dashboard_layout.router, dashboard_ops.router, imports.router,
    tax_codes.router, recurring.router, exchange_rates.router,
    bank_imports.router, stock_locations.router, stock_transfers.router, pick_lists.router,
    bom.router, rate_plans.router,
    grn.router, production_orders.router,
    scrap_reasons.router,
    manufacturing_reports.router,
    subledger.router,
    attachments.router,
    users.router,
    telecom.router,
    telecom_reports.router,
    credit_notes.router,
    assets.router,
    budgets.router,
    purchase_orders.router,
    purchase_demands.router,
    quotations.router,
    comparatives.router,
    gate_inward.router,
    gate_outward.router,
    store_issues.router,
    store_reports.router,
    purchase_reports.router,
    analytic_accounts.router,
    analytic_dimensions.router,
    deferred_revenue.router,
    debit_notes.router,
    advances.router,
    backup.router,
    compliance.router,
    admin.router,
    permissions.router,
    commissions.router,
    promo_rules.router,
    payroll.router,
    attendance.router,
    leave.router,
    expense_claims.router,
    healthcare.router,
    healthcare_reports.router,
    healthcare_dialysis.router,
    weaving.router,
    weaving_reports.router,
    weaving_calculators.router,
    weighbridge.router,
    plc.router,
    spinning.router,
    spinning_reports.router,
    spinning_calculators.router,
    textile_processing.router,
    textile_processing_reports.router,
    system_update.router,
    search.router,
    ai_chat.router,
    alerts.router,
    devices.router,
    tasks.router,
    files.router,
    license_api.router,
    billing.router,
    billing.stripe_router,
    portal.router,
    approvals.router,
    bank_feeds.router,
    pos.router,
    ecommerce.router,
    agent_ext.router,
    inventory_depth.router,
    consolidation.router,
    practice.router,
    leases.router,
    contract_assets.router,
    intercompany.router,
    india_gst.router,
    custom_fields.router,
    form_schema.router,
    print_templates.router,
    ops_tenants.router,
    paddle.router,
    account_data.router,
    security_public.router,
]

# Health is mounted once (no /api/v1 duplicate) — load balancers + Caddy probe it.
app.include_router(health.router)

# PRA / UAE / ZATCA e-Invoice routers mounted separately (not in the shared prefix list above)
app.include_router(pra_router, prefix="/api")
app.include_router(uae_router, prefix="/api")
app.include_router(zatca_router, prefix="/api")
app.include_router(peppol_router, prefix="/api")
app.include_router(uk_mtd_router, prefix="/api")
app.include_router(my_invois_router, prefix="/api")
app.include_router(marketplace.router)

for r in _ROUTERS:
    app.include_router(r)

# ── Version endpoint ──────────────────────────────────────────────────────────

import tomllib as _tomllib
from sqlalchemy import text as _text
from db import engine as _engine

def _read_app_version() -> str:
    try:
        _pyproject = os.path.join(os.path.dirname(__file__), "pyproject.toml")
        with open(_pyproject, "rb") as _f:
            return _tomllib.load(_f)["project"]["version"]
    except Exception:
        return "unknown"

_APP_VERSION = _read_app_version()

@app.get("/api/version")
def get_version():
    """Return the app version and current Alembic revision. No auth required."""
    from services.schema_migrate import file_head as _file_head

    try:
        with _engine.connect() as _conn:
            row = _conn.execute(_text("SELECT version_num FROM alembic_version LIMIT 1")).fetchone()
            alembic_head = row[0] if row else "none"
    except Exception:
        alembic_head = "unknown"
    file_rev = _file_head() or "unknown"
    return {
        "version": _APP_VERSION,
        "alembic_head": alembic_head,
        "alembic_file_head": file_rev,
        "schema_behind": bool(
            alembic_head not in ("unknown", "none", file_rev) and file_rev != "unknown"
        ),
    }


# v1 alias: a thin pass-through that re-mounts every /api/* route at /api/v1/*
# pointing to the same endpoint function. Future v2 breaking changes ship
# under /api/v2/ without disturbing the legacy surface.
from fastapi.routing import APIRoute

_existing_v1_paths: set[str] = set()
for route in list(app.routes):
    if not isinstance(route, APIRoute):
        continue
    if not route.path.startswith("/api/") or route.path.startswith("/api/v1/"):
        continue
    v1_path = "/api/v1/" + route.path[len("/api/"):]
    if v1_path in _existing_v1_paths:
        continue
    _existing_v1_paths.add(v1_path)
    app.add_api_route(
        v1_path,
        route.endpoint,
        methods=list(route.methods),
        name=f"v1_{route.name}",
        response_model=route.response_model,
        status_code=route.status_code,
        tags=route.tags + ["v1"],
        dependencies=route.dependencies,
        summary=route.summary,
        description=route.description,
        deprecated=route.deprecated,
        operation_id=f"v1_{route.operation_id}" if route.operation_id else None,
        include_in_schema=False,  # keep /docs uncluttered while v1 is identical
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("TRUSTED_PROXIES", "127.0.0.1"),
    )
