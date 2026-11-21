# Pilot host (issue #416 / #429 / #431)

Epic [#416](https://github.com/bilalpiaic/Easy-Books/issues/416) stays open until a real tenant is on the Singapore app. This page is the operator path. It does not create the DigitalOcean account or the Paddle seller account.

## Create the app

Spec: [`deploy/digitalocean/app.yaml`](../deploy/digitalocean/app.yaml). Region is `sgp1`. Staging is `easy-books-staging` (`production: false` on Postgres).

```bash
doctl apps create --spec deploy/digitalocean/app.yaml
```

Fill these in the App Platform UI. Do not commit the values.

- `JWT_SECRET_KEY` on api and worker (same value)
- `REDIS_URL` (Valkey in `sgp1`)
- `DATABASE_URL` is bound from the managed database `${db.DATABASE_URL}`

The spec already sets `APP_ENV=production`, `SEED_DEMO=false`, `ALLOW_DEMO_LOGIN=false`, `SIGNUP_ENABLED=false`, `DISABLED_MODULES=healthcare`, and `TENANT_CARD_PAYMENTS=false`. The pre-deploy migrate job sets `APP_ROLE=migrate` and `SEED_DEMO=false`, so a rolling deploy does not load demo companies. API readiness is `GET /api/health/ready`.

After the first deploy:

1. Open the staging URL, accept an owner invite from `POST /api/ops/tenants`, and reach the dashboard.
2. Confirm `SEED_DEMO` is still false in the app env.
3. Run the restore drill below against the managed database and write the measured RTO and RPO into the issue. A laptop rehearsal is not that number.
4. Turn on PITR in the DigitalOcean database settings, schedule a nightly `pg_dump` to a Spaces bucket in `sgp1`, and add an uptime check on `/api/health/ready` (Better Stack or UptimeRobot) with a Telegram alert.
5. Leave production DNS off Vercel. Previews may stay.

Desktop, Compose, and the script installers are not part of this app.

## Bank transfer and comp plans

Pilot tenants do not need a card. `POST /api/ops/tenants` provisions a company and returns an owner invite. Record the bank transfer on your own invoice. Leave `TENANT_CARD_PAYMENTS=false` so a tenant cannot charge their customers through the platform merchant account.

## Paddle (issue #431)

When `PADDLE_CLIENT_TOKEN` and `PADDLE_PRICE_STARTER` / `PADDLE_PRICE_PRO` / `PADDLE_PRICE_ENTERPRISE` are set, Settings → Billing opens Paddle.js instead of Stripe Checkout. Sandbox tokens start with `test_`, or set `PADDLE_ENV=sandbox`. Each click stores a server checkout and sends only its `checkout_ref` as `custom_data`. The signed webhook grants that checkout's plan only when `items[].price.id` is the configured price for it. `custom_data.plan` and `custom_data.tenant_id` do not change quotas or pick a company. A later price change on the stored subscription id updates the plan. Cancellation and payment failure follow that subscription id: cancellation sets `subscription_status=canceled` and suspends the tenant, and payment failure sets `past_due`.

Production checkout with neither Paddle nor Stripe returns 503 and does not change the plan. Stripe routes stay signature-checked and are not the GA rail.

Issue #431 stays open until a sandbox purchase on the seller account upgrades a plan. Issue #432 stays parked until the pilot has been quiet for two weeks.
