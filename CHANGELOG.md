# Changelog

All notable changes to Easy-Books will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [3.4.0] - 2026-12-08

### Added

- **DDoS / abuse hardening.** Sliding-window API rate limits (Redis or in-memory), per-path caps for auth/AI/portal, AI day/month request and token budgets, request body size caps, and rejection of `Content-Length` + chunked smuggling. Optional Cloudflare Turnstile or hCaptcha on signup, login, and forgot-password (progressive after failed logins). Runbook: `docs/SECURITY_DDOS.md` (with Caddy/nginx edge notes). `versionCode` for this release is `30400`.

### Security

- **Cross-company invite takeover (C1).** Existing accounts get pending invites only; accept requires the current password, applies login throttle, never mints a session (TOTP stays on `/login`), and invite APIs no longer return the raw token. Admin password reset and deactivate/delete are membership-scoped — a foreign company cannot rewrite a shared password or set global `User.is_active`.
- **Print-template local file read (C2).** WeasyPrint URL fetcher allows `data:` only; non-data / attachment URLs are stripped before render.
- **Microsoft SSO (C3).** Off unless tenant allowlists are configured; identity is `tid:oid`; never auto-link by email alone.
- **AI write tools (H1/H2).** Write tools enforce RBAC, propose → Confirm with a structured preview that matches the apply payload (including all invoice lines / `product_id`), and wrap tool results as untrusted envelopes for the model.
- **Ecommerce SSRF (H3).** Outbound shop fetches use HTTPS, public DNS, no redirects, DNS pin on connect, and the shared SSRF blocklist (including CGNAT `100.64.0.0/10`).

### Fixed

- Backend AI tool tests: payables/sales agent subsets include `search_documents`; period-close status is read-only; weaving/spinning calculator tools validate Pydantic bodies; store-issue search fixtures use the store-issues API with stock + location.

## [3.3.1] - 2026-12-06

### Fixed

- **Android shell.** A blank `CAPACITOR_SERVER_URL` opens `https://app.easy-books.app` inside the app. Set the variable to `off` to keep the local splash. The Android build fails when `cap sync` writes no server address. `versionCode` for this release is `30301`.

## [3.3.0] - 2026-12-06

### Added

- **OpenCode local AI provider.** A second self-hosted provider beside Ollama. Settings stores the server URL, username, optional HTTP Basic password, and `provider/model` tags. Chat calls OpenCode's stateless `POST /api/experimental/generate/text` endpoint, and accounting tool calls stay inside Easy-Books. Changing the server URL or username clears the saved password unless the same request stores a new one. Writing the default loopback URL or the default username does not clear it.
- **Cloudflare Worker frontend.** An opt-in OpenNext build deploys the UI only. `wrangler deploy` and `wrangler preview` from the repo root build the Worker named `easy-books` before upload. The API and database stay on their current hosts.

### Fixed

- **xAI key errors.** A rejected inference key tells you whether that key came from Settings or `XAI_API_KEY`, instead of dumping the LiteLLM error. Pasted `Bearer` prefixes and quotes are stripped before the key is stored or sent. If looking up where the key came from fails, the original chat error still reaches the client.

## [3.2.0] - 2026-12-05

### Added

#### AI Assistant Expansion
- **New AI agents (5 total):** Added module-specific specialist agents for expanded coverage
  - `screen_help` - Always-on help agent for navigating screens, forms, reports, and workflows
  - `weighbridge` - Weighbridge operations agent (memo/ops, no GL posting)
  - `pos_desk` - Point-of-sale agent for POS registers and shift totals
  - `ecom_sync` - E-commerce sync agent for providers, connections, and import tracking
  - `plc_floor` - Shop-floor PLC agent for device monitoring and event tracking

- **New AI tools (36 total):** Read-only tools across all functional areas
  - **Product help (3 tools):** `search_product_help`, `list_product_help`, `get_books_context` - Search the product catalog and retrieve company context
  - **Weighbridge (3 tools):** `get_wb_summary`, `get_wb_register`, `get_wb_ticket` - Weighbridge ticket operations
  - **POS (3 tools):** `list_pos_registers`, `list_pos_shifts`, `get_pos_shift_totals` - Point-of-sale operations
  - **E-commerce (4 tools):** `list_ecom_providers`, `list_ecom_connections`, `list_ecom_imports`, `get_ecom_mapping_counts` - E-commerce sync operations (tokens never exposed)
  - **Shop floor (3 tools):** `list_plc_devices`, `get_plc_summary`, `list_plc_events` - PLC device monitoring
  - **Document search (1 tool):** `search_documents` - Universal search across 23 document types (invoices, bills, POs, GRNs, payroll runs, etc.) with tenant-scoping and permission-gating
  - **Financial reports (6 tools):** `get_wht_report`, `get_cit_worksheet`, `get_dimensional_pl`, `get_tax_return`, `get_contract_balances`, `get_period_close_status` - Additional financial reporting
  - **Banking (3 tools):** `list_reconciliations`, `get_recon_unmatched`, `get_bank_feed_status` - Bank reconciliation and feed status (no tokens exposed)
  - **Operations (8 tools):** `get_deferred_remaining`, `get_stock_by_warehouse`, `get_dialysis_schedule`, `get_tp_dashboard`, spinning calculators (yield/blend/spindle), weaving calculators (preview/sizing) - Module-specific operational KPIs and calculators
  - **Approvals (1 tool):** `list_pending_approvals` - List pending approval requests across all document types

- **Product help catalog:** 388 exported help topics with module filtering and relevance-ranked search

#### Platform
- **Linux ARM64 support:** Native ARM64 .deb package for Linux installations on ARM hardware
- **Paddle checkout:** Integration for SaaS billing pilot

### Changed
- **AI tool count:** Expanded from 115 to 151 tools (+36)
- **AI agent count:** Remains at 34 agents with 15 agents gaining new tools
- **Tool coverage:** All new tools are read-only, tenant-scoped, and permission-gated

### Security
- E-commerce and banking tools never expose access tokens or secrets
- All document search queries enforce tenant isolation and module/permission gates
- 15k-character output cap on all AI tool responses

---

## [3.1.15] - 2026-11-XX

Previous releases are not documented in this changelog.
See git history for details: `git log --oneline v3.1.15`
