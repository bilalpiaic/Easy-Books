"""Release packaging: Debian/Linux terminal artifacts and the Windows NSIS config.

The stub build proves dpkg-deb wiring without PyInstaller or a Next.js compile.
A real .deb still comes from packaging/linux/build-release.sh on Linux.
The Windows exe is produced on Windows by electron-builder --win nsis.
"""
import os
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / "packaging" / "linux" / "build-release.sh"
LAUNCHER = ROOT / "packaging" / "linux" / "easy-books"


def _run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs)


def test_release_scripts_parse():
    for path in (
        BUILD,
        LAUNCHER,
        ROOT / "desktop" / "build-all.sh",
        ROOT / "desktop" / "scripts" / "prepare-resources.sh",
    ):
        _run(["bash", "-n", str(path)])


def test_dry_run_names_deb_and_tarball():
    out = _run(["bash", str(BUILD), "--dry-run"]).stdout
    assert "mode=stage" in out
    assert "prepare-resources.sh" in out
    assert ".deb" in out
    assert ".tar.gz" in out
    assert "easy-books_" in out


def test_build_all_sh_on_linux_delegates_to_terminal_packager():
    text = (ROOT / "desktop" / "build-all.sh").read_text(encoding="utf-8")
    assert "packaging/linux/build-release.sh" in text
    assert "uname -s" in text
    assert "dist:mac" in text


def test_stub_deb_and_tarball_are_installable_layouts(tmp_path):
    out = tmp_path / "out"
    _run(["bash", str(BUILD), "--stub", "--output", str(out)])
    debs = list(out.glob("*.deb"))
    tars = list(out.glob("*.tar.gz"))
    assert len(debs) == 1, debs
    assert len(tars) == 1, tars

    info = _run(["dpkg-deb", "-I", str(debs[0])]).stdout
    assert "Package: easy-books" in info
    assert "Architecture:" in info
    assert "libcairo2" in info

    listing = _run(["dpkg-deb", "-c", str(debs[0])]).stdout
    assert "./usr/bin/easy-books" in listing
    assert "./opt/easy-books/backend/easybooks-backend" in listing
    assert "./opt/easy-books/frontend/server.js" in listing
    assert "./opt/easy-books/node/bin/node" in listing
    assert "./opt/easy-books/VERSION" in listing

    extract = tmp_path / "extract"
    _run(["dpkg-deb", "-x", str(debs[0]), str(extract)])
    installed = extract / "usr" / "bin" / "easy-books"
    env = {**os.environ, "EB_RELEASE_ROOT": str(extract / "opt" / "easy-books")}
    layout = _run([str(installed), "--print-layout"], env=env).stdout
    assert "backend=" in layout and "easybooks-backend" in layout
    assert "frontend=" in layout and "server.js" in layout
    version = _run([str(installed), "--version"], env=env).stdout.strip()
    assert version  # desktop/package.json version

    # Field tools exec the bundled backend instead of starting servers.
    forwarded = _run(
        [str(installed), "activate-license"],
        env={**env, "EB_DATA_DIR": str(tmp_path / "books")},
    ).stdout
    assert "argv:--activate-license" in forwarded

    tar_root = tmp_path / "tar"
    tar_root.mkdir()
    _run(["tar", "-xzf", str(tars[0]), "-C", str(tar_root)])
    bundled = tar_root / "easy-books" / "easy-books"
    assert bundled.is_file()
    mode = bundled.stat().st_mode
    assert mode & stat.S_IXUSR
    tarball_layout = _run([str(bundled), "--print-layout"]).stdout
    assert "easybooks-backend" in tarball_layout
    readme = (tar_root / "easy-books" / "README.txt").read_text(encoding="utf-8")
    assert "./easy-books" in readme
    assert "127.0.0.1:3000" in readme


def test_launcher_refuses_a_missing_payload(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    proc = subprocess.run(
        ["bash", str(LAUNCHER), "--print-layout"],
        text=True,
        capture_output=True,
        env={**os.environ, "EB_RELEASE_ROOT": str(empty)},
    )
    assert proc.returncode != 0
    assert "not found" in (proc.stderr + proc.stdout).lower()


def test_windows_nsis_config_includes_updater_and_explicit_target():
    yml = (ROOT / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    pkg = (ROOT / "desktop" / "package.json").read_text(encoding="utf-8")
    ps1 = (ROOT / "desktop" / "build-all.ps1").read_text(encoding="utf-8")
    prep = (ROOT / "desktop" / "scripts" / "prepare-resources.ps1").read_text(encoding="utf-8")
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")

    assert "node_modules/**/*" in yml
    assert "!node_modules/electron-updater" not in yml
    assert "target: nsis" in yml
    assert "Easy-Books-Setup-${version}.${ext}" in yml
    assert '"dist:win"' in pkg
    assert "--win nsis" in pkg
    assert "--publish never" in pkg
    assert "npm run dist:win" in ps1
    assert "--win nsis" in ps1
    assert "npm ci" in prep
    assert "robocopy" in prep
    assert "build-linux" in workflow
    assert "packaging/linux/build-release.sh" in workflow
    assert "dist/linux/*.deb" in workflow
    assert "--win nsis --x64" in workflow


def test_prepare_resources_sh_uses_npm_ci():
    text = (ROOT / "desktop" / "scripts" / "prepare-resources.sh").read_text(encoding="utf-8")
    assert "npm ci" in text
    assert "npm install" not in text
