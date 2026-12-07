# DDoS, abuse, and bot defence

Easy-Books is a multi-tenant bookkeeping SaaS (FastAPI + Next.js) that also
ships as an Electron desktop app and a Docker office server. This document
covers **defensive** controls against DDoS, brute force, credential stuffing,
scraping, signup spam, and AI/LLM cost exhaustion.

Application-layer controls live in the backend and are **on by default** with
generous ceilings so desktop / offline installs need **zero extra config**.
Edge controls (Vercel Firewall, Cloudflare WAF, reverse-proxy limits) are
operator steps that cannot be fully expressed in application code.

---

## What the app already does

| Layer | Mechanism | Default |
|-------|-----------|---------|
| Global API rate limit | `RateLimitMiddleware` — per authenticated user/tenant **and** per IP; Redis when `REDIS_URL` is set, in-memory otherwise | 1000/min auth, 100/min anon, 2000/min auth-by-IP |
| Path-specific limits | Stricter buckets for login, signup, forgot/reset password, accept-invite, TOTP, AI chat, portal, health. `/api/v1/*` aliases share the same buckets as `/api/*` | See env table below |
| Login throttle | DB-backed `LoginAttempt` rows (shared across workers) | 10 / 60s / IP |
| Forgot-password throttle | DB-backed `PasswordResetAttempt` | 8/IP and 5/email per 15 min |
| AI hourly cap | Tenant setting + plan ceiling via `sliding_window` | Plan default (free=20/hour) |
| AI daily/monthly budgets | Per-user and per-tenant request + estimated-token budgets (`services/ai_budget.py`) | See env table |
| AI prompt / loop / timeout | Max message chars, tool-loop steps, wall-clock request timeout | 4000 chars / 6 steps / 120s |
| Request hardening | Max body size (Content-Length **and** chunked/streamed bodies), separate upload ceiling, max query string, max `limit` page size | 1 MiB / 26 MiB / 2048 B / 500 |
| Bot protection | Cloudflare Turnstile **or** hCaptcha when keys are set; progressive CAPTCHA after N login failures | Off until keys set |
| Signup gates | Invite/allowlist/disposable/daily cap + CAPTCHA (existing `signup_policy`) | Production requires CAPTCHA + SMTP + … |
| 429 responses | JSON body + `Retry-After` header; structured stderr JSON log (no secrets/PII) | — |

Off-switches (desktop debugging):

- `RATE_LIMIT_ENABLED=false`
- `REQUEST_HARDENING_ENABLED=false`
- `AI_BUDGETS_ENABLED=false`

---

## Environment variables

### Rate limiting

| Variable | Default | Notes |
|----------|---------|-------|
| `RATE_LIMIT_ENABLED` | `true` | Master off-switch |
| `RATE_LIMIT_AUTHENTICATED_PER_MIN` | `1000` | Per JWT identity |
| `RATE_LIMIT_AUTH_IP_PER_MIN` | `2000` | Dual IP cap for authenticated traffic |
| `RATE_LIMIT_UNAUTHENTICATED_PER_MIN` | `100` | Per client IP |
| `RATE_LIMIT_LOGIN_PER_MIN` | `20` | Path rule (in addition to DB throttle) |
| `RATE_LIMIT_SIGNUP_PER_MIN` | `5` | |
| `RATE_LIMIT_FORGOT_PASSWORD_PER_MIN` | `5` | |
| `RATE_LIMIT_RESET_PASSWORD_PER_MIN` | `10` | |
| `RATE_LIMIT_ACCEPT_INVITE_PER_MIN` | `10` | |
| `RATE_LIMIT_TOTP_PER_MIN` | `10` | `/totp/verify` + `/totp/enable` |
| `RATE_LIMIT_AI_CHAT_PER_MIN` | `30` | `/api/ai/chat` |
| `RATE_LIMIT_PORTAL_PER_MIN` | `60` | `/api/portal/*` |
| `RATE_LIMIT_HEALTH_PER_MIN` | `120` | `/api/health` (probes `/live`+`/ready` stay exempt) |
| `LOGIN_ATTEMPT_MAX` | `10` | DB login throttle |
| `LOGIN_ATTEMPT_WINDOW_SEC` | `60` | |
| `REDIS_URL` | unset | When set, sliding windows + AI budgets are shared across workers |
| `TRUSTED_PROXIES` | `127.0.0.1` | Who may set `X-Forwarded-For` (see `client_ip.py`) |

### AI / LLM cost controls

| Variable | Default | Notes |
|----------|---------|-------|
| `AI_BUDGETS_ENABLED` | `true` | |
| `AI_USER_REQUESTS_PER_DAY` | `200` | `0` disables that budget |
| `AI_TENANT_REQUESTS_PER_DAY` | `1000` | |
| `AI_USER_REQUESTS_PER_MONTH` | `4000` | |
| `AI_TENANT_REQUESTS_PER_MONTH` | `20000` | |
| `AI_USER_TOKENS_PER_DAY` | `500000` | Estimated (chars/4 + pipeline ceiling) |
| `AI_TENANT_TOKENS_PER_DAY` | `2000000` | |
| `AI_USER_TOKENS_PER_MONTH` | `8000000` | |
| `AI_TENANT_TOKENS_PER_MONTH` | `40000000` | |
| `AI_MAX_MESSAGE_CHARS` | `4000` | |
| `AI_MAX_STEPS` | `6` | Tool-loop depth |
| `AI_REQUEST_TIMEOUT_SEC` | `120` | `0` disables; SSE emits an `error` event on timeout |
| `ai_rate_limit_per_hour` | plan default | Tenant **Settings → AI** KV (existing) |

### Request hardening

| Variable | Default | Notes |
|----------|---------|-------|
| `REQUEST_HARDENING_ENABLED` | `true` | |
| `MAX_REQUEST_BODY_BYTES` | `1048576` (1 MiB) | Non-upload JSON/API |
| `MAX_UPLOAD_BODY_BYTES` | `27262976` (~26 MiB) | Attachments / imports / backup |
| `MAX_UPLOAD_BYTES` | `26214400` (25 MiB) | Existing attachments check |
| `MAX_QUERY_STRING_BYTES` | `2048` | → HTTP 414 |
| `MAX_PAGE_SIZE` | `500` | Rejects `?limit=` above this |

### Bot protection (CAPTCHA)

| Variable | Default | Notes |
|----------|---------|-------|
| `TURNSTILE_SITE_KEY` / `TURNSTILE_SECRET` | unset | Cloudflare Turnstile |
| `HCAPTCHA_SITE_KEY` / `HCAPTCHA_SECRET` | unset | Alternative to Turnstile |
| `CAPTCHA_ALWAYS` | `false` | Require CAPTCHA on login + forgot even with zero failures |
| `CAPTCHA_AFTER_FAILURES` | `3` | Progressive: require after N recent *failed* logins from IP |
| `CAPTCHA_FAILURE_WINDOW_SEC` | `900` | Window for progressive count |

Both site key **and** secret are required before CAPTCHA is enforced (otherwise the
UI cannot render a widget). Production signup preflight fails closed on a missing
site key the same way it does on a missing secret. `GET /api/security/public-config`
exposes `captcha.required_now` when the progressive gate is already tripped for the
caller IP so `/login` and `/forgot-password` can mount the widget before the
next POST. Successful logins flip `LoginAttempt.failed=false` so shared-NAT
successes do not permanently trip the gate. Upload body ceilings apply only to
exact upload roots / children (`/api/backup` ≠ `/api/backups`). `MAX_PAGE_SIZE`
rejects **every** duplicate `limit=` value via Starlette's decoded query params
(so percent-encoded names like `l%69mit` cannot skip the gate) and rejects
non-positive values (`limit=-1` is unbounded on SQLite). Rate limiting
runs **before** request hardening so oversize 413s still consume the IP bucket.
AI token budgets meter the current message **plus** prior history, system prompt,
and a tool-result ceiling — not only `len(message)//4`.

Frontend reads `GET /api/security/public-config` (site key only — never the secret).

---

## Operator steps (cannot be done in code alone)

### Vercel (frontend / preview / production UI)

1. **Vercel Firewall → Attack Challenge Mode** — enable during active volumetric
   attacks on the Next.js deployment.
2. **Firewall rate-limit rules** (suggested starting points):
   - `/api/auth/login` — 20 req / min / IP
   - `/api/auth/signup` — 5 req / min / IP
   - `/api/auth/forgot-password` — 5 req / min / IP
   - `/api/*` — 120 req / min / IP (burst higher for authenticated SPA traffic)
3. Keep the **API origin** (FastAPI) behind Cloudflare or a private network;
   do not expose uvicorn directly to the public internet on Vercel-adjacent hosts.

### Cloudflare (API / office edge)

1. Proxy the API hostname (orange cloud).
2. **WAF managed rules** + Bot Fight Mode (or Super Bot Fight on paid plans).
3. **Rate limiting rules** mirroring the path table above.
4. Optionally require Turnstile at the edge for `/api/auth/*` in addition to
   the app-level progressive CAPTCHA.
5. Set `TRUSTED_PROXIES` on the API to Cloudflare’s published IP ranges (or
   your load balancer) so `X-Forwarded-For` is honoured safely.

### Docker office server (Caddy / nginx)

- `Caddyfile` — `request_body` size limits on the API host. Rate-limit plugin
  notes are commented in-file (standard Caddy image has no rate_limit module;
  prefer Cloudflare in front, or build Caddy with `caddy-ratelimit`).
- `nginx/nginx.conf` — `client_max_body_size`, `limit_req_zone` for `/api/auth/`
  and general `/api/`.
- Uvicorn: `docker-entrypoint.sh` sets keep-alive / graceful shutdown timeouts;
  long AI SSE requests rely on the proxy `proxy_read_timeout` (120s+).

### Redis

Set `REDIS_URL` on every API replica (Compose already does). Without Redis,
limits are **per process** — fine for desktop / single-node, insufficient for
horizontally scaled SaaS.

---

## Logging and alerting

Blocked attempts emit one JSON line on stderr, for example:

```json
{"ts":"2026-12-07T21:00:00Z","component":"security","event":"rate_limited","path":"/api/auth/login","kind":"path","limit":20,"retry_after":45,"identity":"203.0.113.9"}
```

Events: `rate_limited`, `login_throttled`, `forgot_password_throttled`,
`ai_hourly_quota_exceeded`, `ai_budget_exceeded`, `captcha_required_or_failed`,
`body_too_large`, `query_too_large`, `page_size_rejected`.

Ship stderr to your log stack and alert on spikes of `rate_limited` /
`captcha_*` / `ai_budget_exceeded`. Passwords, tokens, and raw emails are
never logged.

---

## Desktop / offline

No extra env vars are required. In-memory limiters and CAPTCHA-off-when-unset
keep the Electron and script-installer paths working. Use the off-switches
above only when deliberately stress-testing without ceilings.
