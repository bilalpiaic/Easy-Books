# Easy-Books — Development Roadmap

_Last reviewed: 2026-11-11. Product code through the mill, Studio, localization, and desktop installer work is on `main` (app version **3.1.15**). The open queue is production hosting, not new industry modules._

## Status summary

**What is shipped.** v5 IFRS + country packs, v6 growth A/B, entitlements/Studio (#370–#376), Weighbridge (#391), UK MTD + Malaysia MyInvois (#306), the Capacitor shell (#307), and the SOC 2 evidence catalogue (#309) are on `main`. Nine demo tenants, dual-home dashboards (layout schema v4), and Node 24 images are current. Human-visible dates are `dd-mmm-yy`.

**What is open.** [Epic #416](https://github.com/bilalpiaic/Easy-Books/issues/416) stays open for the host. Application issues #418–#428 and #430 are done (#470, #471). Still open:

- **#429** — create the DigitalOcean App Platform app in **`sgp1`** and record a restore drill on that host. Operator steps: [`docs/PILOT_HOST.md`](PILOT_HOST.md). Local rehearsal tool: [`docs/RESTORE_DRILL.md`](RESTORE_DRILL.md).
- **#431** — a Paddle sandbox purchase that upgrades a plan. Settings → Billing opens the Paddle overlay when price ids are set. The webhook grants the plan for the price that was paid, on the server-issued checkout, and ignores client `custom_data`. Stripe stays dormant. Bank transfer stays an ops comp plan ([`docs/PILOT_HOST.md`](PILOT_HOST.md)).
- **#432** — soak, then turn on `RLS_ENFORCE`, `REFRESH_TOKENS_ENABLED`, and `PURGE_TENANTS`.

Desktop, Compose, and script installers stay first-class. Vercel + Neon is the preview path. Spec: [`deploy/digitalocean/app.yaml`](../deploy/digitalocean/app.yaml).

The September 2026 [production launch plan](superpowers/plans/2026-09-06-production-launch.md) (Stripe live keys, Vercel backend, Neon PITR) is **superseded** by #416. Stripe stays dormant; card checkout at GA is Paddle (#431). Do not reopen #307, #308 (declarative marketplace only), or #309.

### Wave C — Pilot (code on `main`; host account still to create)

`SIGNUP_ENABLED` defaults off in production. `POST /api/ops/tenants` provisions a company and returns an owner invite link without SMTP. `DISABLED_MODULES=healthcare` 404s healthcare routes and blocks install. `POST /api/ops/imports` loads the JSON export shape, including a desktop SQLite extract of customers, invoices, and journal lines (dry-run by default), into a new tenant with new primary keys. Unbalanced journals are rejected. Healthcare rows are refused while that module is disabled. Paddle checkout and `/api/paddle/webhook` are idempotent; production checkout without Paddle or Stripe is 503 and does not change the plan. `TENANT_CARD_PAYMENTS` defaults off. App spec: `deploy/digitalocean/app.yaml`.

### Wave D — GA (code; flags default off)

RLS shadow policies ship in Alembic `0092_saas_waves` (owner bypass until `RLS_ENFORCE=true`). `services/rls.widen_scope` is the consolidation/intercompany escape. Refresh tokens rotate when `REFRESH_TOKENS_ENABLED=true` (15-minute access, native clients via `X-EB-Client: native`). `GET /api/account/export` and `POST /api/account/deletion-request` give a 30-day grace; purge runs only with `PURGE_TENANTS=true` after that grace. `SESSION_SCOPED_TENANT=true` stops `POST /api/auth/switch-tenant` from writing `User.tenant_id`. Open signup in production is refused until Turnstile, email verification, SMTP, and the disposable-domain block are configured.

### Wave A — Trust (in the tree)

| Issue | Status |
|-------|--------|
| **#418** | Closed. Authenticated file routes. Public `/uploads` is not the download path. |
| **#419** | Closed. Production defaults: no demo seed, no demo login, owner TOTP, JWT secret required. |
| **#420** | Closed. One Stripe webhook. Unsigned bodies rejected in production. Offline checkout is 503 in production. Event ids are deduped. |
| **#421** | Closed. Cross-tenant invoice, bill, and healthcare tests in `tests/test_tenant_isolation.py`. |
| **#422** | Closed. `0011` uses SQL `TRUE`. `lock_timeout` is 5s in `alembic/env.py`. `scripts/check_alembic.py` enforces one head. |
| **#423** | Closed. Node 24 in images and workflows. |

### Wave B — Multi-replica (closed)

#424 pool, `APP_ROLE`, migrations off API boot · #425 schedulers once · #426 `services/storage.py` · #427 live/ready probes and `TRUSTED_PROXIES` · #428 Fernet secrets, SSRF guard, self-update off in production. #430 (invite-only ops, healthcare 404, mill SQLite import) is closed. #429, #431, and #432 stay open.

**v6 Growth Track [#298](https://github.com/bilalpiaic/Easy-Books/issues/298):** A + B **landed on `main`** (PRs #323–#351). The table below is history, not a build queue.

**Complete:** **v5 Competitive Track** — [#254](https://github.com/bilalpiaic/Easy-Books/issues/254) (IFRS + tax packs + SaaS harden). All children #255–#271 shipped.

---

### A — Practice & money UX ([#298](https://github.com/bilalpiaic/Easy-Books/issues/298))

| Issue | Title | Status |
|-------|-------|--------|
| **#299** | Accountant practice depth — firm dashboard, onboarding, cross-client permissions | **Shipped** PR #324 — close on GitHub |
| **#300** | Multi-currency document/payment UX polish | **Shipped** PR #323 — close on GitHub |
| **#301** | Bank feeds — Open Banking / statement sync depth | **Shipped** PR #344 — close on GitHub |

### B — Vertical operations

| Issue | Title | Status |
|-------|-------|--------|
| **#302** | Multi-warehouse WMS — transfers, pick/pack, reservation | **Shipped** PRs #346 / #351 — close on GitHub |
| **#303** | Payroll depth — leave, expenses, statutory packs | **Shipped** leave PR #347 — close v1; statutory packs later |
| **#304** | POS module — counter sales → invoice/stock/cash | **Shipped** PR #345 — close on GitHub |
| **#305** | eCommerce connectors — Shopify / WooCommerce / Daraz | **Shipped** PR #350 — close v1 |

### C — Platforms & GTM

| Issue | Title | Status |
|-------|-------|--------|
| **#306** | Additional country localization packs | **Shipped** PR #405 — UK MTD + Malaysia MyInvois |
| **#307** | Native mobile shell (iOS/Android) on the PWA | **Shipped** PR #407 — Capacitor shell + push hook |
| **#308** | Marketplace partner code execution / signed extensions | **Wontfix** — declarative manifests + #376 bundles |
| **#309** | SOC 2–oriented evidence pack | **Shipped** PR #406 — controls map + admin ZIP; not a certification |
| **#370–#376** | Entitlements, catalog audience, Studio-lite | **Shipped** PRs #377–#383 |
| **#118** remainder | Require TOTP for `owner` + hide/block demo logins | **Shipped in code** — set `REQUIRE_OWNER_TOTP=true` and `ALLOW_DEMO_LOGIN=false` on production |
| **#390** | Self-service forgot-password from login | **Shipped** PR #393 |
| **#391** | First-party mill Weighbridge workspace | **Shipped** PR #400 — hub, tickets, first/second weigh, register; memo/ops, no extra GL |
| **Weighbridge** | Private mill Marketplace listing + Studio bundle | **Shipped** #384 listing, #387 mill visibility / Add-ons discovery |

### Shipped foundations (not v6 — do not reopen)

Practice switcher v1 (#220), MRP depth (#221–#224), PWA (#226), marketplace manifests (#227), Playwright (#228), Storybook (#229), country packs (#264–#266) + WHT/CIT (#267), IFRS suite (#255–#262), SaaS harden (#268–#271).

---

## Shipped history (recent)

### v5.x — IFRS Track A + country packs + SaaS harden (2026-08)

| Feature | Detail |
|---------|--------|
| **Consolidation (#255)** | Holding entity graph, worksheet propose/post, IC/NCI elims, `/consolidation` |
| **Intercompany (#261)** | IC flag on invoice/bill, auto mirror draft, recon report `/intercompany/recon` |
| **IFRS 16 leases (#256)** | RoU + liability schedule, period post, maturity disclosure, `/leases` |
| **IFRS 15 remainder (#259)** | Relative-SSP multi-element allocation, contract assets (1140), `/contract-balances` |
| **Assets depth (#258)** | Componentization, impairment/reversal, disposal, rollforward `/assets/rollforward` |
| **Dimensions (#260)** | Up to 3 `AnalyticDimension`s, mandatory dims, dimensional P&L |
| **Inventory depth (#257)** | Landed cost, lot/serial, NRV valuation UI |
| **Close / audit pack (#262)** | Period checklist + auditor ZIP |
| **Tax engine (#263)** | Effective-dated `TaxRateHistory` |
| **Saudi ZATCA (#264)** | `sa_zatca` module — sandbox clear/report, TLV QR, submission logs |
| **India GST (#265)** | `in_gst` module — place of supply, CGST/SGST/IGST, GSTR-1/3B |
| **Peppol / EU VAT (#266)** | `eu_peppol` module — BIS Billing 3.0 UBL, AP submit, submission logs |
| **WHT + CIT (#267)** | Vendor withholding on bill payments (Cr 2265), CIT worksheet + adjustments |
| **SaaS harden (#268–#271)** | Bank feeds, approvals, portal, webhooks/DLQ/quotas |
| **Party closing + settings (#297)** | Customer/vendor list closing balances; decimal 0/2/4; more currencies |

### Older releases

See git history and prior sections in `BLUEPRINT.md` / `README.md` for v3.x–v4.x feature catalogs (search, auto-update, PRA, HRM, purchase/store, AI assistant, etc.).
