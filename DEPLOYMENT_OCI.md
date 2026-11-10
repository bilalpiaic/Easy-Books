# Easy-Books — Oracle Cloud Infrastructure Deployment

> Optional VM path using the same Compose stack as an office server. It is **not** the locked pilot host. Epic #416 targets DigitalOcean App Platform in `sgp1` after Waves A and B ([`docs/ROADMAP.md`](./docs/ROADMAP.md)).

This guide deploys Easy-Books on an OCI Compute VM using the production Docker Compose stack:

```text
Internet
   │
   ├── app.example.com ──► Caddy ──► Next.js frontend
   └── api.example.com ──► Caddy ──► FastAPI backend
                              │
                    PostgreSQL + Redis
```

The repository includes `docker-compose.prod.yml`, PostgreSQL, Redis, Caddy, database migrations, a background worker, and production Docker images.

> **Production recommendation:** use PostgreSQL, HTTPS, strong secrets, backups, and a reserved public IP. Do not expose PostgreSQL, Redis, port 8000, or port 3000 to the Internet.

---

## 1. OCI prerequisites

Create the following resources in Oracle Cloud Infrastructure:

- A compartment
- A VCN with Internet connectivity
- An Ubuntu 22.04 or Ubuntu 24.04 Compute instance
- A reserved public IPv4 address
- A public subnet with an Internet Gateway
- An SSH key pair

For a small production deployment, start with at least:

- 2 OCPUs
- 8 GB RAM minimum; 16 GB is preferable when building images on the VM
- 50 GB or more boot volume
- AMD/x86 architecture to minimize native-package compatibility issues

### OCI ingress rules

Add these ingress rules to the subnet security list or Network Security Group:

| Protocol | Port | Source |
|---|---:|---|
| TCP | 22 | Your own public IP only |
| TCP | 80 | `0.0.0.0/0` |
| TCP | 443 | `0.0.0.0/0` |

Do not add public rules for ports `3000`, `8000`, `5432`, or `6379`.

---

## 2. Configure DNS

Create two DNS `A` records pointing to the OCI reserved public IP:

```text
app.example.com    A    YOUR_RESERVED_PUBLIC_IP
api.example.com    A    YOUR_RESERVED_PUBLIC_IP
```

Replace `example.com` with your real domain. Verify DNS before starting the application:

```bash
dig +short app.example.com
dig +short api.example.com
```

Both records should return the OCI public IP.

---

## 3. Connect to OCI and install Docker

Connect as the Ubuntu user:

```bash
ssh -i ~/.ssh/oci_easybooks ubuntu@YOUR_RESERVED_PUBLIC_IP
```

Install Docker and required utilities:

```bash
sudo apt-get update
sudo apt-get upgrade -y
sudo apt-get install -y git docker.io docker-compose-v2 openssl

sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
```

Log out and reconnect so the Docker group membership takes effect:

```bash
exit
ssh -i ~/.ssh/oci_easybooks ubuntu@YOUR_RESERVED_PUBLIC_IP

docker --version
docker compose version
```

If Ubuntu's firewall is enabled, configure it as follows. Replace `YOUR_PUBLIC_IP` with your own IP address:

```bash
sudo ufw allow from YOUR_PUBLIC_IP to any port 22 proto tcp
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

---

## 4. Clone the repository

The repository is private, so configure a GitHub SSH deploy key or use an HTTPS token.

```bash
mkdir -p ~/apps
cd ~/apps
git clone git@github.com:bilalpiaic/Easy-Books.git
cd Easy-Books
```

Alternatively, clone with HTTPS using a GitHub token:

```bash
git clone https://github.com/bilalpiaic/Easy-Books.git
```

Do not commit production secrets to the repository.

---

## 5. Create the production environment file

```bash
cd ~/apps/Easy-Books
cp .env.prod.example .env.prod
chmod 600 .env.prod
nano .env.prod
```

Set at least these values:

```dotenv
APP_ENV=production

POSTGRES_USER=easybooks
POSTGRES_PASSWORD=REPLACE_WITH_A_LONG_RANDOM_PASSWORD
POSTGRES_DB=easybooks

DATABASE_URL=postgresql://easybooks:REPLACE_WITH_A_LONG_RANDOM_PASSWORD@postgres:5432/easybooks
DATABASE_URL_DIRECT=postgresql://easybooks:REPLACE_WITH_A_LONG_RANDOM_PASSWORD@postgres:5432/easybooks

DB_SSLMODE=disable
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=5

JWT_SECRET_KEY=REPLACE_WITH_A_RANDOM_SECRET
DATA_ENCRYPTION_KEY=REPLACE_WITH_A_FERNET_KEY

SEED_DEMO=false
ALLOW_DEMO_LOGIN=false
REQUIRE_OWNER_TOTP=true

FRONTEND_ORIGIN=https://app.example.com
API_HOST=api.example.com
APP_HOST=app.example.com

STORAGE_BACKEND=local
ENABLE_SELF_UPDATE=false
```

Generate a JWT secret:

```bash
openssl rand -hex 32
```

Generate a Fernet-compatible encryption key:

```bash
python3 - <<'PY'
import base64
import os
print(base64.urlsafe_b64encode(os.urandom(32)).decode())
PY
```

Use a different random password for PostgreSQL. The password must match in `POSTGRES_PASSWORD`, `DATABASE_URL`, and `DATABASE_URL_DIRECT`.

For production, leave these settings disabled unless you deliberately need them:

```dotenv
SEED_DEMO=false
ALLOW_DEMO_LOGIN=false
```

---

## 6. Configure the frontend API URL

The frontend needs to know the public FastAPI URL because the production stack uses separate subdomains:

```text
https://app.example.com  → frontend
https://api.example.com  → backend
```

The frontend Docker image must be built with:

```text
NEXT_PUBLIC_API_URL=https://api.example.com
```

Update `.github/workflows/deploy.yml` if using the repository's GitHub Actions image build. Change:

```yaml
build-args: |
  NEXT_PUBLIC_API_URL=
```

to:

```yaml
build-args: |
  NEXT_PUBLIC_API_URL=https://api.example.com
```

Or use a GitHub repository variable:

```yaml
build-args: |
  NEXT_PUBLIC_API_URL=${{ vars.NEXT_PUBLIC_API_URL }}
```

Then create this repository variable:

```text
NEXT_PUBLIC_API_URL=https://api.example.com
```

Rebuild and publish the frontend image after changing this value. It is a build-time setting and is not fixed by changing `.env.prod` after the image has already been built.

---

## 7. Authenticate to GitHub Container Registry

The production Compose file pulls:

```text
ghcr.io/bilalpiaic/easy-books-backend
ghcr.io/bilalpiaic/easy-books-frontend
```

If the images are private, create a GitHub token with `read:packages` permission and log in on the OCI VM:

```bash
echo "YOUR_GITHUB_TOKEN" | \
  docker login ghcr.io \
  --username bilalpiaic \
  --password-stdin
```

Do not place the token in `.env.prod` or commit it to Git.

---

## 8. Start Easy-Books

Pull the production images and start the services:

```bash
cd ~/apps/Easy-Books

export TAG=latest

docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  pull

docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  up -d
```

The stack contains:

- `backend` — FastAPI API
- `migrate` — Alembic database migration job
- `frontend` — Next.js application
- `worker` — ARQ background worker
- `postgres` — PostgreSQL 16
- `redis` — Redis 7
- `caddy` — HTTPS reverse proxy

Check service status:

```bash
docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  ps
```

View logs:

```bash
docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  logs -f migrate backend frontend worker caddy
```

Caddy requests TLS certificates automatically when both DNS and ports 80/443 are correctly configured.

Open the application at:

```text
https://app.example.com
```

Test the API health endpoint:

```bash
curl -i https://api.example.com/api/health/live
```

---

## 9. Backups

The production Compose file stores PostgreSQL data in the `pg_data` Docker volume. Create regular PostgreSQL dumps and copy them to OCI Object Storage or another independent backup location.

Create `/home/ubuntu/apps/Easy-Books/backup-postgres.sh`:

```bash
#!/usr/bin/env bash
set -euo pipefail

cd /home/ubuntu/apps/Easy-Books
mkdir -p backups

docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  exec -T postgres \
  pg_dump -U easybooks -d easybooks \
  | gzip > "backups/easybooks-$(date +%Y-%m-%d).sql.gz"

find backups -type f -mtime +14 -delete
```

Make it executable and schedule a nightly backup:

```bash
chmod +x /home/ubuntu/apps/Easy-Books/backup-postgres.sh
(crontab -l 2>/dev/null; \
  echo "0 2 * * * /home/ubuntu/apps/Easy-Books/backup-postgres.sh") | crontab -
```

For production accounting data, also:

- Upload backups to OCI Object Storage.
- Enable bucket versioning or retention where appropriate.
- Test restoring a backup before relying on it.
- Back up uploaded files if `STORAGE_BACKEND=local` is used.

---

## 10. Updating Easy-Books

For a manual update:

```bash
cd ~/apps/Easy-Books
git pull

export TAG=latest

docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  pull

docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  up -d
```

The `migrate` service runs before the backend service and applies Alembic migrations. Do not remove the `pg_data` volume during an update.

---

## 11. GitHub Actions deployment

The repository includes `.github/workflows/deploy.yml`, which can build and push Docker images to GHCR and deploy to the OCI VM over SSH.

Configure this repository variable:

```text
DEPLOY_ENABLED=true
```

Configure these repository secrets:

```text
DEPLOY_HOST=YOUR_RESERVED_PUBLIC_IP
DEPLOY_USER=ubuntu
DEPLOY_SSH_KEY=YOUR_PRIVATE_SSH_KEY
DEPLOY_PATH=/home/ubuntu/apps/Easy-Books
```

Update the SSH deployment script so it always loads `.env.prod`:

```yaml
script: |
  cd ${{ secrets.DEPLOY_PATH }}
  export TAG=${{ github.sha }}
  docker compose \
    -f docker-compose.prod.yml \
    --env-file .env.prod \
    pull
  docker compose \
    -f docker-compose.prod.yml \
    --env-file .env.prod \
    up -d
```

The workflow must also build the frontend with:

```yaml
build-args: |
  NEXT_PUBLIC_API_URL=https://api.example.com
```

After configuration, pushing to `main` runs tests, builds images, publishes them to GHCR, and deploys the selected image tag to OCI.

---

## 12. Troubleshooting

### Caddy does not issue certificates

Check DNS and Caddy logs:

```bash
dig +short app.example.com
dig +short api.example.com

docker compose -f docker-compose.prod.yml --env-file .env.prod logs caddy
```

Verify that OCI security lists/NSGs and UFW allow ports 80 and 443.

### The frontend loads but login fails

Verify that the frontend image was built with:

```text
NEXT_PUBLIC_API_URL=https://api.example.com
```

Also verify:

```dotenv
FRONTEND_ORIGIN=https://app.example.com
```

Rebuild and republish the frontend image after changing `NEXT_PUBLIC_API_URL`.

### Docker cannot pull images

Log in to GHCR again and confirm the GitHub token has `read:packages` permission:

```bash
docker login ghcr.io
```

### The migration service fails

Inspect migration and database logs:

```bash
docker compose \
  -f docker-compose.prod.yml \
  --env-file .env.prod \
  logs migrate postgres
```

Inside Docker, the database hostname must be `postgres`, not `localhost`:

```dotenv
DATABASE_URL=postgresql://easybooks:PASSWORD@postgres:5432/easybooks
```

### The VM runs out of memory during an image build

Use a larger Compute shape, add swap, or build images in GitHub Actions and only pull the resulting images on OCI. The repository's GitHub Actions workflow already supports building and publishing the backend and frontend images.

---

## Deployment checklist

- [ ] OCI Compute VM created with a reserved public IP
- [ ] Ports 22, 80, and 443 configured
- [ ] DNS `A` records point to the VM
- [ ] Docker installed and enabled
- [ ] Private repository access configured
- [ ] `.env.prod` created with strong secrets
- [ ] `SEED_DEMO=false`
- [ ] `ALLOW_DEMO_LOGIN=false`
- [ ] `FRONTEND_ORIGIN` matches the app domain
- [ ] `API_HOST` and `APP_HOST` match DNS
- [ ] Frontend built with `NEXT_PUBLIC_API_URL`
- [ ] GHCR authentication configured
- [ ] Migrations completed successfully
- [ ] HTTPS health check passes
- [ ] PostgreSQL backups scheduled
- [ ] Backup restoration tested
