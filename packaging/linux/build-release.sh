#!/usr/bin/env bash
# Build the Debian/Linux terminal release from the staged desktop payload.
#
# The payload is the same tree desktop/scripts/prepare-resources.sh produces
# (PyInstaller backend + Next.js standalone + portable Node). This script
# wraps it in:
#   dist/linux/easy-books_<version>_<arch>.deb
#   dist/linux/easy-books-<version>-linux-<arch>.tar.gz
#
# Architecture is the host (dpkg --print-architecture): amd64 on x86_64,
# arm64 on aarch64. --expect-arch refuses a different host. It does not
# relabel a binary. A real payload is packed only when the host glibc
# matches the libc6 floor in debian/control.in (Ubuntu 24.04, both arches).
#
# Usage:
#   ./packaging/linux/build-release.sh                  # stage, then pack
#   ./packaging/linux/build-release.sh --skip-staging   # reuse desktop/resources
#   ./packaging/linux/build-release.sh --payload DIR    # pack an existing tree
#   ./packaging/linux/build-release.sh --stub           # tiny fake payload (tests)
#   ./packaging/linux/build-release.sh --dry-run        # print artifact paths
#   ./packaging/linux/build-release.sh --output DIR
#   ./packaging/linux/build-release.sh --expect-arch amd64|arm64
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

die() { printf '%s\n' "$*" >&2; exit 1; }

SKIP_STAGING=0
STUB=0
DRY=0
PAYLOAD=""
OUT=""
EXPECT_ARCH=""

usage() {
  sed -n '2,22p' "$0"
}

while [ $# -gt 0 ]; do
  case "$1" in
    --skip-staging) SKIP_STAGING=1 ;;
    --stub) STUB=1 ;;
    --dry-run) DRY=1 ;;
    --payload)
      shift
      [ $# -gt 0 ] || die "--payload needs a directory"
      PAYLOAD="$1"
      ;;
    --output)
      shift
      [ $# -gt 0 ] || die "--output needs a directory"
      OUT="$1"
      ;;
    --expect-arch)
      shift
      [ $# -gt 0 ] || die "--expect-arch needs amd64 or arm64"
      EXPECT_ARCH="$1"
      ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown argument: $1" ;;
  esac
  shift
done

if [ "$STUB" -eq 1 ] && [ -n "$PAYLOAD" ]; then
  die "Use only one of --stub and --payload."
fi

read_version() {
  python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["version"], end="")' \
    "$ROOT/desktop/package.json"
}

deb_arch() {
  if command -v dpkg >/dev/null 2>&1; then
    dpkg --print-architecture
    return
  fi
  case "$(uname -m)" in
    x86_64|amd64) printf '%s\n' amd64 ;;
    aarch64|arm64) printf '%s\n' arm64 ;;
    *) die "Unsupported CPU arch: $(uname -m)" ;;
  esac
}

# The floor is the libc6 dependency in the control template, not a second copy.
libc6_floor() {
  sed -n 's/.*libc6 (>= \([0-9][0-9.]*\)).*/\1/p' "$HERE/debian/control.in" | head -n 1
}

host_glibc() {
  getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}'
}

# A stub payload is a shell fixture for tests. A real freeze is linked against
# this machine's glibc, so the declared floor has to be that version.
assert_freeze_glibc() {
  local floor host
  floor="$(libc6_floor)"
  [ -n "$floor" ] || die "debian/control.in is missing libc6 (>= X.Y)."
  host="$(host_glibc)"
  [ -n "$host" ] || die "Could not read the host glibc (getconf GNU_LIBC_VERSION)."
  if [ "$host" != "$floor" ]; then
    die "Host glibc is ${host} but debian/control.in requires libc6 (>= ${floor}). Freeze on Ubuntu 24.04 (amd64 or arm64), which ships glibc ${floor}. Refusing to pack a binary linked against a different glibc."
  fi
}

VERSION="$(read_version)"
DEB_VERSION="$(printf '%s' "$VERSION" | tr '-' '~')"
ARCH="$(deb_arch)"
case "$EXPECT_ARCH" in
  "") ;;
  amd64|arm64)
    if [ "$EXPECT_ARCH" != "$ARCH" ]; then
      die "This machine is ${ARCH} ($(uname -m)); refusing to label the package ${EXPECT_ARCH}."
    fi
    ;;
  *)
    die "--expect-arch must be amd64 or arm64 (got ${EXPECT_ARCH}). The package architecture is the host architecture."
    ;;
esac
OUT="${OUT:-$ROOT/dist/linux}"
DEB_NAME="easy-books_${DEB_VERSION}_${ARCH}.deb"
TAR_NAME="easy-books-${VERSION}-linux-${ARCH}.tar.gz"

if [ "$DRY" -eq 1 ]; then
  printf 'version=%s\n' "$VERSION"
  printf 'arch=%s\n' "$ARCH"
  printf 'libc6_floor=%s\n' "$(libc6_floor)"
  printf 'deb=%s\n' "$OUT/$DEB_NAME"
  printf 'tarball=%s\n' "$OUT/$TAR_NAME"
  if [ "$STUB" -eq 1 ]; then
    printf 'mode=stub\n'
  elif [ -n "$PAYLOAD" ]; then
    printf 'mode=payload\n'
  elif [ "$SKIP_STAGING" -eq 1 ]; then
    printf 'mode=skip-staging\n'
  else
    printf 'mode=stage\n'
    printf 'staging=%s\n' "$ROOT/desktop/scripts/prepare-resources.sh"
  fi
  exit 0
fi

command -v dpkg-deb >/dev/null 2>&1 || die "dpkg-deb is required to build the .deb (install the dpkg package)."

if [ "$STUB" -eq 0 ]; then
  assert_freeze_glibc
fi

make_stub() {
  local dest="$1"
  rm -rf "$dest"
  mkdir -p "$dest/backend" "$dest/frontend" "$dest/node/bin"
  cat > "$dest/backend/easybooks-backend" <<'EOF'
#!/bin/sh
printf 'argv:%s\n' "$*"
exit 0
EOF
  printf '%s\n' '// stub next server' > "$dest/frontend/server.js"
  cat > "$dest/node/bin/node" <<'EOF'
#!/bin/sh
printf 'node-stub\n'
exit 0
EOF
  chmod 755 "$dest/backend/easybooks-backend" "$dest/node/bin/node"
}

STAGE_TMP=""
cleanup() {
  [ -n "$STAGE_TMP" ] && rm -rf "$STAGE_TMP"
}
trap cleanup EXIT

if [ "$STUB" -eq 1 ]; then
  STAGE_TMP="$(mktemp -d)"
  PAYLOAD="$STAGE_TMP/payload"
  make_stub "$PAYLOAD"
elif [ -z "$PAYLOAD" ]; then
  if [ "$SKIP_STAGING" -eq 0 ]; then
    bash "$ROOT/desktop/scripts/prepare-resources.sh"
  fi
  PAYLOAD="$ROOT/desktop/resources"
fi

[ -d "$PAYLOAD" ] || die "Payload directory not found: $PAYLOAD"
[ -e "$PAYLOAD/backend/easybooks-backend" ] || die "Payload is missing backend/easybooks-backend ($PAYLOAD)"
[ -f "$PAYLOAD/frontend/server.js" ] || die "Payload is missing frontend/server.js ($PAYLOAD)"
[ -e "$PAYLOAD/node/bin/node" ] || die "Payload is missing node/bin/node ($PAYLOAD)"

WORK="$(mktemp -d)"
# Keep WORK until we finish; STAGE_TMP is only the stub payload.
# shellcheck disable=SC2064
trap 'rm -rf "$WORK" ${STAGE_TMP:+"$STAGE_TMP"}' EXIT

OPT="$WORK/deb/opt/easy-books"
mkdir -p "$OPT" "$WORK/deb/usr/bin" "$WORK/deb/usr/share/doc/easy-books" "$WORK/deb/DEBIAN" "$WORK/tar/easy-books"

cp -a "$PAYLOAD/backend" "$OPT/backend"
cp -a "$PAYLOAD/frontend" "$OPT/frontend"
cp -a "$PAYLOAD/node" "$OPT/node"
printf '%s\n' "$VERSION" > "$OPT/VERSION"
chmod 755 "$OPT/backend/easybooks-backend" "$OPT/node/bin/node" || true

install -m 755 "$HERE/easy-books" "$WORK/deb/usr/bin/easy-books"
sed -e "s/@VERSION@/$DEB_VERSION/" -e "s/@ARCH@/$ARCH/" \
  "$HERE/debian/control.in" > "$WORK/deb/DEBIAN/control"
install -m 755 "$HERE/debian/postinst" "$WORK/deb/DEBIAN/postinst"
install -m 755 "$HERE/debian/prerm" "$WORK/deb/DEBIAN/prerm"
install -m 755 "$HERE/debian/postrm" "$WORK/deb/DEBIAN/postrm"
install -m 644 "$HERE/debian/copyright" "$WORK/deb/usr/share/doc/easy-books/copyright"
chmod 644 "$WORK/deb/DEBIAN/control"

(
  cd "$WORK/deb"
  find . -type f ! -path './DEBIAN/*' -print0 | sort -z | xargs -0 md5sum
) > "$WORK/deb/DEBIAN/md5sums"
chmod 644 "$WORK/deb/DEBIAN/md5sums"

mkdir -p "$OUT"
DEB_PATH="$OUT/$DEB_NAME"
rm -f "$DEB_PATH"
if dpkg-deb --help 2>&1 | grep -q root-owner-group; then
  dpkg-deb --root-owner-group -Zxz --build "$WORK/deb" "$DEB_PATH"
else
  dpkg-deb -Zxz --build "$WORK/deb" "$DEB_PATH"
fi

# Tarball is extracted and run in place: ./easy-books sits beside backend/.
cp -a "$OPT/." "$WORK/tar/easy-books/"
install -m 755 "$HERE/easy-books" "$WORK/tar/easy-books/easy-books"
cat > "$WORK/tar/easy-books/README.txt" <<EOF
Easy-Books ${VERSION} for Linux (${ARCH})

Run from this directory:

    ./easy-books

Then open http://127.0.0.1:3000
Books are stored in ~/.easy-books (override with EB_DATA_DIR).
Stop with Ctrl+C, or from another terminal: ./easy-books stop

Debian package (same bits): ${DEB_NAME}
    sudo dpkg -i ${DEB_NAME}
    easy-books
EOF

TAR_PATH="$OUT/$TAR_NAME"
rm -f "$TAR_PATH"
tar -C "$WORK/tar" -czf "$TAR_PATH" easy-books

printf 'Wrote %s\n' "$DEB_PATH"
printf 'Wrote %s\n' "$TAR_PATH"
