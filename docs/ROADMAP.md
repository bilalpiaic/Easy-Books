# Easy-Books — Development Roadmap

_Last reviewed: 2026-11-10. Product code through the mill, Studio, localization, and desktop installer work is on `main` (app version **3.1.13**). The open queue is production hosting, not new industry modules._

## Status summary

**What is shipped.** v5 IFRS + country packs, v6 growth A/B, entitlements/Studio (#370–#376), Weighbridge (#391), UK MTD + Malaysia MyInvois (#306), the Capacitor shell (#307), and the SOC 2 evidence catalogue (#309) are on `main`. Nine demo tenants, dual-home dashboards (layout schema v4), and Node 24 images are current. Human-visible dates are `dd-mmm-yy`.

**What is open.** [Epic #416](https://github.com/bilalpiaic/Easy-Books/issues/416) — Production SaaS: trust, multi-replica, thin host. Child issues **#418–#432** are the build order. Do not treat Vercel + Neon as the paying-tenant host. The pilot host, once Waves A and B are green, is DigitalOcean App Platform in **`sgp1`** (web, API, ARQ worker, migrate job, Managed Postgres 16, Valkey, Spaces). Desktop, Compose, and script installers stay first-class on every change.

The September 2026 [production launch plan](superpowers/plans/2026-09-06-production-launch.md) (Stripe live keys, Vercel backend, Neon PITR) is **superseded** by #416. Stripe stays dormant; card checkout at GA is Paddle (#431). Do not reopen #307, #308 (declarative marketplace only), or #309.

### Wave A — Trust (start here)

| Issue | Title | Status |
|-------|-------|--------|
| **#422** | Alembic upgrades an empty Postgres 16 to one head | **In progress** — `0011_stock_locations` boolean inserts use SQL `TRUE`; CI gate `backend/scripts/check_alembic.py` (one head; duplicate prefixes `0023`/`0024`/`0025`/`0027` grandfathered). Still open: `lock_timeout`, drift gate as a hard fail |
| **#421** | Cross-tenant isolation suite (id routes + create FKs) on Postgres | Open |
| **#420** | One signed Stripe webhook; no silent paid upgrades | Open |
| **#419** | Fail-closed production defaults (demo login, seed, TOTP, JWT secret) | Open |
| **#418** | Authenticated logos, avatars, and PDFs | Open |
| **#423** | Node 24 in CI and images | **Shipped on `main`** — `node:24-alpine` and workflow `node-version: "24"` |

### Wave B — Multi-replica (after A)

#424 pool + `APP_ROLE` + migrations off API boot · #425 background jobs once per cluster · #426 one object-storage layer · #427 live/ready probes, Redis limits, real client IPs · #428 encrypt integration secrets, SSRF guard, no self-update on SaaS.

### Wave C — Pilot (after B)

#429 App Platform in `sgp1` · #430 invite-only ops, healthcare API kill switch, desktop tenant import · #431 Paddle Merchant of Record.

### Wave D — GA (after a quiet pilot)

#432 RLS, open signup, refresh tokens, export/delete. Not a launch blocker.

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
