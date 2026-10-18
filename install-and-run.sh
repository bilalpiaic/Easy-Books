#!/usr/bin/env bash
#
# Easy-Books — one-click install & run (macOS / Linux).
#
# Auto-installs everything it needs (no pre-installed Python or Node required):
#   • uv         — self-installs; also provisions Python 3.12 automatically
#   • Node.js    — uses your system Node if present, else downloads a local
#                  portable copy into ./.node (no system install, no admin)
# Then builds the app and launches it at http://127.0.0.1:3000.
#
# Re-run any time. Pass --rebuild to force a fresh frontend build.
# Data (database + uploads + secret) lives in $EB_DATA_DIR (default ~/.easy-books).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
# First launch after a zip/copy install: make update.sh executable so the
# documented post-install `./update.sh` works without a manual chmod.
chmod +x "$ROOT/update.sh" "$ROOT/install-and-run.sh" 2>/dev/null || true
# Optional OneDrive/Google Drive portable mode (easy-books-portable.env or
# .easy-books-portable). Leaves EB_DATA_DIR at ~/.easy-books when unset.
# shellcheck disable=SC1091
. "$ROOT/portable/apply-env.sh"
NODE_VERSION="24.11.0"

log()  { printf "\n\033[1;33m▶ %s\033[0m\n" "$*"; }
die()  { printf "\n\033[1;31m✖ %s\033[0m\n" "$*" >&2; exit 1; }

command -v curl >/dev/null 2>&1 || die "curl is required (it ships with macOS and most Linux)."

# ── 1. uv (provides Python 3.12 too) ──────────────────────────────────────────
if ! command -v uv >/dev/null 2>&1; then
  log "Installing uv (Python toolchain manager)…"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
command -v uv >/dev/null 2>&1 || die "uv install failed — see https://docs.astral.sh/uv/"

# ── 2. Node.js (system, else local portable download) ─────────────────────────
if command -v node >/dev/null 2>&1; then
  NODE_BIN="$(command -v node)"
else
  NODE_DIR="$ROOT/.node"
  if [ ! -x "$NODE_DIR/bin/node" ]; then
    log "Downloading a local Node.js $NODE_VERSION (no system install)…"
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"
    [ "$os" = "darwin" ] && plat="darwin" || plat="linux"
    arch="$(uname -m)"; case "$arch" in
      x86_64|amd64) arch="x64";;
      aarch64|arm64) arch="arm64";;
      *) die "Unsupported CPU arch: $arch (install Node 24+ manually, then re-run).";;
    esac
    url="https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-${plat}-${arch}.tar.gz"
    mkdir -p "$NODE_DIR"
    curl -fsSL "$url" | tar -xz -C "$NODE_DIR" --strip-components=1 \
      || die "Node download failed ($url). Check your internet connection."
  fi
  export PATH="$NODE_DIR/bin:$PATH"
  NODE_BIN="$NODE_DIR/bin/node"
fi

# ── 3. Backend dependencies (uv fetches Python 3.12 if missing) ───────────────
# --frozen installs exactly what's in the committed uv.lock without
# re-resolving it — plain `uv sync` can rewrite the lockfile on every launch
# (platform-specific resolution drift) and that local edit then blocks
# `git pull --ff-only` in update.sh once upstream also touches the file (#138).
log "Installing backend dependencies…"
( cd backend && uv sync --frozen )

# WeasyPrint (Save PDF) needs Pango/Cairo shared libs. On Debian/Ubuntu/WSL2
# install them once; Docker images bake them into backend/Dockerfile.
if [ "$(uname -s)" = "Linux" ]; then
  if ! ( cd backend && uv run python -c "from weasyprint import HTML" >/dev/null 2>&1 ); then
    # libffi8 = bookworm/trixie+; bullseye still ships libffi7
    WEASY_PKGS="libcairo2 libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 shared-mime-info fonts-dejavu-core"
    if apt-cache show libffi8 >/dev/null 2>&1; then
      WEASY_PKGS="$WEASY_PKGS libffi8"
    else
      WEASY_PKGS="$WEASY_PKGS libffi7"
    fi
    if command -v apt-get >/dev/null 2>&1; then
      log "Installing WeasyPrint system libraries (Pango/Cairo)…"
      if [ "$(id -u)" -eq 0 ]; then
        apt-get update -qq && apt-get install -y --no-install-recommends $WEASY_PKGS \
          || echo "⚠ apt install of WeasyPrint libs failed — Save PDF will return 503 until fixed."
      elif command -v sudo >/dev/null 2>&1; then
        sudo apt-get update -qq && sudo apt-get install -y --no-install-recommends $WEASY_PKGS \
          || echo "⚠ Could not install WeasyPrint libs (sudo). Run: sudo apt-get install -y $WEASY_PKGS"
      else
        echo "⚠ WeasyPrint import failed. Install: apt-get install -y $WEASY_PKGS"
      fi
    else
      echo "⚠ WeasyPrint import failed (Pango/Cairo missing). Install the equivalent packages for your distro."
    fi
  fi
fi

# ── 4. Frontend build (skipped if already built; --rebuild forces it) ─────────
# Rebuild when forced, when there's no build yet, OR when the code has moved on
# since the last build (so a git pull / update always recompiles the UI — a
# stale bundle must never hide new features).
HEAD_COMMIT="$(git rev-parse HEAD 2>/dev/null || true)"
BUILT_COMMIT="$(cat frontend/.next/.built-commit 2>/dev/null || true)"
# Read the app version from frontend/package.json so the UI version badge shows
# the correct release string, not the fallback "dev".
APP_VERSION="$(uv run python3 -c "import json; print(json.load(open('frontend/package.json'))['version'],end='')" 2>/dev/null || echo "dev")"
if [ "${1:-}" = "--rebuild" ] || [ ! -f frontend/.next/standalone/server.js ] \
   || { [ -n "$HEAD_COMMIT" ] && [ "$HEAD_COMMIT" != "$BUILT_COMMIT" ]; }; then
  log "Building the app (first run or update can take a few minutes)…"
  # Drop local-only FloatingStack if present (phone experiment; never upstream).
  # Lives here as well as update.sh so the *first* pull that brings this script
  # still cleans up before `next build` — old update.sh has already passed its
  # own pre-pull guard by the time it execs us.
  if [ -f frontend/src/components/mobile/FloatingStack.tsx ]; then
    echo "⚠ Removing local-only frontend/src/components/mobile (breaks next build)."
    rm -rf frontend/src/components/mobile
  fi
  layout="frontend/src/app/(dashboard)/layout.tsx"
  if [ -f "$layout" ] && grep -q FloatingStack "$layout" 2>/dev/null; then
    echo "⚠ Restoring layout.tsx (local FloatingStack import)."
    git checkout -- "$layout" 2>/dev/null || true
  fi
  BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  (
    cd frontend
    # Skip lifecycle scripts during install: @serwist/turbopack pulls @swc/core
    # whose native postinstall Bus-errors on some ARM/Android hosts and aborts
    # the whole update. Serwist bundles the SW with esbuild (useNativeEsbuild:
    # true in serwist/route.ts), so @swc/core is unused — we only re-run the
    # installers we actually need.
    # npm ci installs the committed lockfile and never rewrites it. Plain
    # `npm install` dirties frontend/package-lock.json on Debian (different
    # npm/optional-deps) and then blocks the next `git pull --ff-only`.
    npm ci --ignore-scripts \
      || die "npm ci failed (lockfile out of sync with package.json?)"
    # esbuild is required (Serwist SW bundler); fail the update if it can't install.
    [ -f node_modules/esbuild/install.js ] \
      || die "esbuild missing after npm ci"
    node node_modules/esbuild/install.js \
      || die "esbuild native binary install failed"
    # Optional / best-effort — build can proceed without these.
    for script in \
      node_modules/unrs-resolver/postinstall.js \
      node_modules/sharp/install/check.js
    do
      if [ -f "$script" ]; then
        node "$script" || true
      fi
    done
    # Match uvicorn bind (127.0.0.1) and the browser URL we open. Baking
    # "localhost" breaks demo login when localhost resolves to IPv6 ::1.
    NEXT_PUBLIC_APP_VERSION="$APP_VERSION" \
    NEXT_PUBLIC_GIT_COMMIT="${HEAD_COMMIT:-dev}" \
    NEXT_PUBLIC_BUILD_DATE="$BUILD_DATE" \
    NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://127.0.0.1:8000}" \
    npx next build
  )
  # Next 'standalone' does not copy these — required for the server to serve them.
  cp -r frontend/.next/static  frontend/.next/standalone/.next/static
  cp -r frontend/public        frontend/.next/standalone/public
  # Write version.json ONLY into the standalone tree. Writing into
  # frontend/public/ dirties a tracked file and blocks the next
  # `git pull --ff-only` in update.sh (common Debian/script-install failure).
  printf '{"version":"%s","commit":"%s","built":"%s"}\n' \
    "$APP_VERSION" "${HEAD_COMMIT:-dev}" "$BUILD_DATE" \
    > frontend/.next/standalone/public/version.json
  [ -n "$HEAD_COMMIT" ] && echo "$HEAD_COMMIT" > frontend/.next/.built-commit
fi

# ── 5. Launch (both servers, localhost only) ──────────────────────────────────
export EB_DATA_DIR="${EB_DATA_DIR:-$HOME/.easy-books}"
export FRONTEND_ORIGIN="${FRONTEND_ORIGIN:-http://localhost:3000,http://127.0.0.1:3000}"  # allow both hosts so the browser is not CORS-blocked
export SEED_DEMO="${SEED_DEMO:-true}"       # auto-load full demo data on first install; set SEED_DEMO=false for a clean install
export APP_ENV="${APP_ENV:-local}"
export EB_STANDALONE="${EB_STANDALONE:-true}"  # 15-day demo-login trial on this premises install
mkdir -p "$EB_DATA_DIR"

# Free ports from any previous run so the fresh backend binds — and so no stale
# process holds the SQLite file lock when we migrate next.
# Debian minimal often lacks `lsof`; fall back to `fuser` / `ss` (iproute2).
free_port() {
  local port="$1"
  local pids=""
  if command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -ti "tcp:${port}" 2>/dev/null || true)"
  elif command -v fuser >/dev/null 2>&1; then
    fuser -k "${port}/tcp" >/dev/null 2>&1 || true
    return 0
  elif command -v ss >/dev/null 2>&1; then
    pids="$(ss -lptn "sport = :${port}" 2>/dev/null \
      | sed -n 's/.*pid=\([0-9][0-9]*\).*/\1/p' | sort -u | tr '\n' ' ')"
  fi
  # shellcheck disable=SC2086
  [ -n "${pids:-}" ] && kill $pids 2>/dev/null || true
}
for port in 8000 3000; do
  free_port "$port"
done

# Migrate the user's DB forward so updates apply new columns (not just tables).
# Fail loud rather than start the app on a half-migrated schema.
# Auto-backup before any migration so users can roll back by restoring the file.
log "Checking for pending database migrations…"
PENDING="$( cd backend && PYTHONPATH=. uv run alembic check 2>&1 )" && HAS_PENDING=0 || HAS_PENDING=1
if [ "$HAS_PENDING" = "1" ]; then
  BACKUP_DIR="$EB_DATA_DIR/backups"
  mkdir -p "$BACKUP_DIR"
  STAMP="$(date +%Y%m%d_%H%M%S)"
  for db_file in "$EB_DATA_DIR"/*.db; do
    [ -f "$db_file" ] && cp "$db_file" "$BACKUP_DIR/$(basename "$db_file" .db)_$STAMP.bak" && \
      log "  Backed up $(basename "$db_file") → backups/$(basename "$db_file" .db)_$STAMP.bak"
  done
fi
log "Applying database migrations…"
( cd backend && PYTHONPATH=. uv run alembic upgrade head ) \
  || die "Database migration failed — restore from $EB_DATA_DIR/backups/ if needed. See the error above."

# First-run demo data: load the 5 fully-populated demo companies so the demo
# logins work immediately. Idempotent (skips once present); skipped entirely
# when SEED_DEMO=false. ~20-30s on first install only.
log "Loading demo data (first run only; set SEED_DEMO=false to skip)…"
( cd backend && PYTHONPATH=. uv run python -m scripts.autoseed_demo ) \
  || echo "  (demo seeding skipped/failed — non-fatal; the app still starts)"

log "Starting Easy-Books — data folder: $EB_DATA_DIR"
( cd backend && PYTHONPATH=. uv run python -m uvicorn main:app --host 127.0.0.1 --port 8000 ) &
BACK=$!
( cd frontend && PORT=3000 HOSTNAME=127.0.0.1 "$NODE_BIN" .next/standalone/server.js ) &
FRONT=$!

trap 'kill $BACK $FRONT 2>/dev/null || true' EXIT INT TERM
# Wait until the API answers — opening login too early → demo "Failed to fetch".
log "Waiting for the API to become ready…"
ready=0
for i in $(seq 1 60); do
  if curl -sf --max-time 2 http://127.0.0.1:8000/api/version >/dev/null 2>&1; then
    ready=1
    break
  fi
  if ! kill -0 "$BACK" 2>/dev/null; then
    break
  fi
  sleep 1
done
if [ "$ready" != "1" ]; then
  echo "Backend did not become ready on http://127.0.0.1:8000." >&2
  die "Backend failed to start — see output above, then re-run ./install-and-run.sh (or ./update.sh)."
fi
log "Easy-Books is running at  http://127.0.0.1:3000   (press Ctrl+C to stop)"
( command -v xdg-open >/dev/null && xdg-open http://127.0.0.1:3000/login >/dev/null 2>&1 ) \
  || ( command -v open >/dev/null && open http://127.0.0.1:3000/login ) \
  || true
wait
