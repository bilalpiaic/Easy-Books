#!/usr/bin/env bash
# Build a desktop release.
#
#   Linux:  Debian/Linux terminal package (.deb + .tar.gz) via
#           packaging/linux/build-release.sh. Native host architecture
#           (amd64 on x86_64, arm64 on aarch64). Not an Electron AppImage.
#   macOS:  Electron .dmg (signing needs APPLE_ID / Developer ID).
#
# Windows NSIS is desktop/build-all.ps1 (the PyInstaller sidecar is OS-specific).
#
# Usage:  ./desktop/build-all.sh                  (full build)
#         ./desktop/build-all.sh --skip-staging   (fast repackage; reuse resources)
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
REPO_ROOT="$(cd .. && pwd)"
SKIP_STAGING=0; PUBLISH=0
EXTRA=()
for a in "$@"; do
  case "$a" in
    --skip-staging) SKIP_STAGING=1 ;;
    --publish) PUBLISH=1 ;;
    --dry-run) EXTRA+=(--dry-run) ;;
    *) echo "Unknown argument: $a" >&2; exit 1 ;;
  esac
done

# Linux terminal release uses the same staged resources, then dpkg-deb.
if [ "$(uname -s)" = "Linux" ]; then
  args=()
  [ "$SKIP_STAGING" -eq 1 ] && args+=(--skip-staging)
  if [ "$PUBLISH" -eq 1 ]; then
    echo "NOTE: the .deb and tarball are uploaded by the tag release workflow, not electron-builder --publish."
  fi
  bash "$REPO_ROOT/packaging/linux/build-release.sh" "${args[@]}" "${EXTRA[@]}"
  exit 0
fi

# Ensure Node/npm on PATH (system -> portable ./.node -> download).
if ! command -v npm >/dev/null 2>&1; then
  NODE_DIR="$REPO_ROOT/.node"
  if [ ! -x "$NODE_DIR/bin/node" ]; then
    nv="24.11.0"
    os="$(uname -s | tr '[:upper:]' '[:lower:]')"; [ "$os" = darwin ] && plat=darwin || plat=linux
    arch="$(uname -m)"; case "$arch" in x86_64|amd64) arch=x64;; aarch64|arm64) arch=arm64;; esac
    mkdir -p "$NODE_DIR"
    curl -fsSL "https://nodejs.org/dist/v$nv/node-v$nv-$plat-$arch.tar.gz" | tar -xz -C "$NODE_DIR" --strip-components=1
  fi
  export PATH="$NODE_DIR/bin:$PATH"
fi

# Stop a running instance so the build can overwrite its output.
for port in 8000 3000; do
  pids="$(lsof -ti tcp:"$port" 2>/dev/null || true)"
  [ -n "$pids" ] && kill $pids 2>/dev/null || true
done

if [ "$SKIP_STAGING" -eq 0 ]; then
  echo "[1/3] Staging resources (PyInstaller backend + Next.js build + portable Node)..."
  ./scripts/prepare-resources.sh
  cd "$ROOT"
else
  [ -f "$ROOT/resources/frontend/server.js" ] || { echo "ERROR: --skip-staging but resources are not staged; run without it once."; exit 1; }
  echo "[1/3] --skip-staging: reusing existing desktop/resources."
fi

echo "[2/3] Installing desktop (Electron) dependencies..."
npm install

if [ "$PUBLISH" -eq 1 ]; then
  [ -n "${GH_TOKEN:-}" ] || { echo "ERROR: set GH_TOKEN before --publish (e.g. export GH_TOKEN=\$(gh auth token))"; exit 1; }
  echo "[3/3] Building + PUBLISHING the macOS disk image..."
  npx electron-builder --mac dmg --config electron-builder.yml --publish always
else
  echo "[3/3] Building the macOS disk image (electron-builder --mac dmg)..."
  npm run dist:mac
fi

echo "Done. Output in $ROOT/dist:"
ls -1 "$ROOT/dist" 2>/dev/null | grep -E '\.dmg$' || true
