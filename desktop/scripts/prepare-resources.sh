#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RES="$ROOT/desktop/resources"; NODE_VERSION="24.11.0"
rm -rf "$RES"; mkdir -p "$RES"

# Ensure Node/npm is on PATH for the frontend build. Prefer system node; else
# reuse the portable ./.node that install-and-run.sh sets up; else fetch it.
if ! command -v npm >/dev/null 2>&1; then
  NODE_DIR="$ROOT/.node"
  if [ ! -x "$NODE_DIR/bin/node" ]; then
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"; [ "$os" = darwin ] && plat=darwin || plat=linux
    arch="$(uname -m)"; case "$arch" in x86_64|amd64) arch=x64;; aarch64|arm64) arch=arm64;; esac
    mkdir -p "$NODE_DIR"
    curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-$plat-$arch.tar.gz" | tar -xz -C "$NODE_DIR" --strip-components=1
  fi
  export PATH="$NODE_DIR/bin:$PATH"
fi

# Read version from desktop/package.json and write VERSION for run_packaged._app_version()
APP_VERSION=$(node -e "process.stdout.write(require('$ROOT/desktop/package.json').version)")
printf '%s' "$APP_VERSION" > "$ROOT/backend/VERSION"
echo "App version: $APP_VERSION"

# PyInstaller on Linux rewrites RPATH with patchelf. The tag workflow
# installs it in build-linux; a local freeze needs the same package.
if [ "$(uname -s)" = "Linux" ] && ! command -v patchelf >/dev/null 2>&1; then
  if command -v apt-get >/dev/null 2>&1 && [ "$(id -u)" -eq 0 ]; then
    apt-get update -qq && apt-get install -y --no-install-recommends patchelf
  elif command -v apt-get >/dev/null 2>&1 && command -v sudo >/dev/null 2>&1; then
    sudo apt-get update -qq && sudo apt-get install -y --no-install-recommends patchelf
  else
    echo "patchelf is required to freeze the Linux backend (apt-get install patchelf)." >&2
    exit 1
  fi
fi

# Backend binary
( cd "$ROOT/backend" && uv run pyinstaller easybooks-backend.spec )
cp -r "$ROOT/backend/dist/easybooks-backend" "$RES/backend"
# Stop any running Easy-Books instance first — its frontend server (port 3000)
# keeps frontend/.next/standalone open, so `next build` fails with EBUSY.
# lsof is optional: Debian build hosts often only have ss/fuser.
for port in 8000 3000; do
  if command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -ti tcp:"$port" 2>/dev/null || true)"
    # shellcheck disable=SC2086
    [ -n "$pids" ] && kill $pids 2>/dev/null || true
  elif command -v fuser >/dev/null 2>&1; then
    fuser -k "${port}/tcp" >/dev/null 2>&1 || true
  fi
done
rm -rf "$ROOT/frontend/.next/standalone"

# Frontend standalone. npm ci matches the committed lockfile so a release
# build does not rewrite it (that drift blocks the next git pull on Debian).
( cd "$ROOT/frontend" && npm ci && NEXT_PUBLIC_APP_VERSION="$APP_VERSION" npx next build )
cp -r "$ROOT/frontend/.next/static"  "$ROOT/frontend/.next/standalone/.next/static"
cp -r "$ROOT/frontend/public"        "$ROOT/frontend/.next/standalone/public"
mkdir -p "$RES/frontend"; cp -r "$ROOT/frontend/.next/standalone/." "$RES/frontend/"
# Portable Node
os="$(uname -s|tr '[:upper:]' '[:lower:]')"; [ "$os" = darwin ] && plat=darwin || plat=linux
arch="$(uname -m)"; case "$arch" in x86_64|amd64) arch=x64;; arm64|aarch64) arch=arm64;; esac
curl -fsSL "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-$plat-$arch.tar.gz" \
  | tar -xz -C "$RES" && mv "$RES/node-v$NODE_VERSION-$plat-$arch" "$RES/node"
echo "Staged → $RES"
