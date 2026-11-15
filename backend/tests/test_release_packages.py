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
    assert "arch=" in out
    assert "libc6_floor=2.39" in out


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
    host = _run(["dpkg", "--print-architecture"]).stdout.strip()
    assert "Package: easy-books" in info
    assert f"Architecture: {host}" in info
    assert debs[0].name.endswith(f"_{host}.deb")
    assert "libcairo2" in info
    assert "libc6 (>= 2.39)" in info
    assert "libc6 (>= 2.31)" not in info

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


def _payload(tmp_path: Path) -> Path:
    payload = tmp_path / "payload"
    (payload / "backend").mkdir(parents=True)
    (payload / "node" / "bin").mkdir(parents=True)
    (payload / "frontend").mkdir()
    (payload / "backend" / "easybooks-backend").write_text("#!/bin/sh\n", encoding="utf-8")
    (payload / "node" / "bin" / "node").write_text("#!/bin/sh\n", encoding="utf-8")
    (payload / "frontend" / "server.js").write_text("// stub\n", encoding="utf-8")
    return payload


def test_data_dir_refuses_shared_tmp_without_home(tmp_path):
    payload = _payload(tmp_path)
    base = {k: v for k, v in os.environ.items() if k not in ("HOME", "EB_DATA_DIR")}
    base["EB_RELEASE_ROOT"] = str(payload)
    for home in (None, ""):
        env = dict(base)
        if home is not None:
            env["HOME"] = home
        proc = subprocess.run(
            [str(LAUNCHER), "--print-layout"],
            text=True,
            capture_output=True,
            env=env,
        )
        combined = proc.stdout + proc.stderr
        assert proc.returncode != 0
        assert "/tmp/.easy-books" not in combined
        assert "EB_DATA_DIR" in combined
        assert "shared temporary folder" in combined


def test_data_dir_uses_home_when_it_is_a_directory(tmp_path):
    payload = _payload(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k != "EB_DATA_DIR"}
    env["HOME"] = str(home)
    env["EB_RELEASE_ROOT"] = str(payload)
    out = _run([str(LAUNCHER), "--print-layout"], env=env).stdout
    assert f"data={home}/.easy-books" in out


def test_data_dir_refuses_home_that_is_not_a_directory(tmp_path):
    payload = _payload(tmp_path)
    fake_home = tmp_path / "not-a-directory"
    fake_home.write_text("x", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k != "EB_DATA_DIR"}
    env["HOME"] = str(fake_home)
    env["EB_RELEASE_ROOT"] = str(payload)
    proc = subprocess.run(
        [str(LAUNCHER), "--print-layout"],
        text=True,
        capture_output=True,
        env=env,
    )
    assert proc.returncode != 0
    assert "/tmp/.easy-books" not in (proc.stdout + proc.stderr)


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
    assert "patchelf" in text


def test_launcher_pins_backend_port_and_clears_listen_ports():
    """Ambient PORT must not move the API off the port the health check uses."""
    text = LAUNCHER.read_text(encoding="utf-8")
    env_fn = text.split("export_runtime_env()", 1)[1].split("\n}\n", 1)[0]
    assert "export PORT=8000" in env_fn
    assert 'export PORT="${PORT' not in env_fn
    start = text.split("cmd_start()", 1)[1]
    assert "free_our_listeners 8000" in start
    assert "free_our_listeners 3000" in start
    assert "export PORT=3000" in start
    assert "-sTCP:LISTEN" in text
    assert "ss -lptn" in text
    assert "fuser -k" not in text
    assert "lsof -ti" not in text
    assert "kill -TERM" in text
    assert "kill -KILL" in text
    assert "wait_ours_and_port" in text
    assert "did not release port" in start


def test_sidecar_exe_selection_skips_unrelated_processes():
    """our_sidecar_exe matches the Electron rule without opening a port."""
    text = LAUNCHER.read_text(encoding="utf-8")
    body = "our_sidecar_exe()" + text.split("our_sidecar_exe()", 1)[1].split("\nlistener_pids()", 1)[0]
    script = f"""
set -euo pipefail
ROOT=/opt/easy-books
{body}
check() {{
  if our_sidecar_exe "$1"; then printf 'ours %s\\n' "$2"; else printf 'leave %s\\n' "$2"; fi
}}
check /opt/easy-books/backend/easybooks-backend backend
check /opt/easy-books/node/bin/node bundled-node
check /home/someone/easybooks-backend other-copy
check /usr/lib/firefox/firefox firefox
check /usr/bin/node system-node
check /opt/easy-books-other/bin/node lookalike
check "" empty
"""
    out = _run(["bash", "-c", script]).stdout.splitlines()
    assert out == [
        "ours backend",
        "ours bundled-node",
        "ours other-copy",
        "leave firefox",
        "leave system-node",
        "leave lookalike",
        "leave empty",
    ]


def test_reap_decision_kills_only_sidecars_still_ours():
    """SIGKILL is chosen only for a pid that is still our sidecar, without a live port."""
    text = LAUNCHER.read_text(encoding="utf-8")
    body = "reap_decision()" + text.split("reap_decision()", 1)[1].split("\n# Stop leftover", 1)[0]
    script = f"""
set -euo pipefail
pid_still_ours() {{
  case "$1" in
    42) return 0 ;;
    *) return 1 ;;
  esac
}}
{body}
reap_decision 42 99
"""
    out = _run(["bash", "-c", script]).stdout.splitlines()
    assert out == ["kill 42", "gone 99"]


def test_launcher_port_pin_beats_ambient_port(tmp_path):
    out = tmp_path / "out"
    _run(["bash", str(BUILD), "--stub", "--output", str(out)])
    deb = next(out.glob("*.deb"))
    extract = tmp_path / "extract"
    _run(["dpkg-deb", "-x", str(deb), str(extract)])
    backend = extract / "opt" / "easy-books" / "backend" / "easybooks-backend"
    backend.write_text("#!/bin/sh\nprintf 'port:%s\\n' \"$PORT\"\n", encoding="utf-8")
    backend.chmod(0o755)
    env = {
        **os.environ,
        "PORT": "5555",
        "EB_RELEASE_ROOT": str(extract / "opt" / "easy-books"),
        "EB_DATA_DIR": str(tmp_path / "books"),
    }
    forwarded = _run([str(extract / "usr" / "bin" / "easy-books"), "activate-license"], env=env)
    assert forwarded.stdout.strip() == "port:8000"


def test_postrm_announces_removal_only():
    script = ROOT / "packaging" / "linux" / "debian" / "postrm"
    text = script.read_text(encoding="utf-8")
    assert "remove|purge" in text
    upgrade = subprocess.run(["sh", str(script), "upgrade"], text=True, capture_output=True, check=True)
    assert upgrade.stdout == ""
    removed = subprocess.run(["sh", str(script), "remove"], text=True, capture_output=True, check=True)
    assert "Easy-Books removed" in removed.stdout
    purged = subprocess.run(["sh", str(script), "purge"], text=True, capture_output=True, check=True)
    assert "Easy-Books removed" in purged.stdout


def test_expect_arch_refuses_a_foreign_label():
    host = _run(["dpkg", "--print-architecture"]).stdout.strip()
    assert host in ("amd64", "arm64")
    good = _run(["bash", str(BUILD), "--dry-run", "--expect-arch", host])
    assert f"arch={host}\n" in good.stdout
    assert f"_{host}.deb" in good.stdout
    foreign = "arm64" if host == "amd64" else "amd64"
    bad = subprocess.run(
        ["bash", str(BUILD), "--dry-run", "--expect-arch", foreign],
        text=True,
        capture_output=True,
    )
    assert bad.returncode != 0
    assert "refusing to label" in bad.stderr
    assert f"_{foreign}.deb" not in bad.stdout


def test_real_payload_refuses_a_different_glibc(tmp_path):
    payload = _payload(tmp_path)
    out = tmp_path / "out"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    getconf = bindir / "getconf"
    getconf.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = GNU_LIBC_VERSION ]; then printf '%s\\n' 'glibc 2.41'; exit 0; fi\n"
        "exec /usr/bin/getconf \"$@\"\n",
        encoding="utf-8",
    )
    getconf.chmod(0o755)
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
    host = _run(["dpkg", "--print-architecture"]).stdout.strip()
    bad = subprocess.run(
        ["bash", str(BUILD), "--payload", str(payload), "--output", str(out), "--expect-arch", host],
        text=True,
        capture_output=True,
        env=env,
    )
    assert bad.returncode != 0
    assert "2.41" in bad.stderr
    assert "2.39" in bad.stderr
    assert list(out.glob("*.deb")) == []

    # Stub packages are shell fixtures. They are not a glibc freeze.
    stub = _run(
        ["bash", str(BUILD), "--stub", "--output", str(tmp_path / "stub")],
        env=env,
    )
    assert "Wrote" in stub.stdout


def test_control_template_keeps_libc_floor_for_arm64():
    raw = (ROOT / "packaging" / "linux" / "debian" / "control.in").read_text(encoding="utf-8")
    rendered = raw.replace("@VERSION@", "3.1.14").replace("@ARCH@", "arm64")
    assert "Architecture: arm64\n" in rendered
    assert "libc6 (>= 2.39)" in rendered
    assert "@ARCH@" not in rendered
    script = BUILD.read_text(encoding="utf-8")
    assert "dpkg --print-architecture" in script
    assert "aarch64|arm64)" in script
    assert "printf '%s\\n' arm64" in script


def test_linux_freeze_job_installs_patchelf_on_glibc_239():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    linux = workflow.split("build-linux:", 1)[1].split("build-macos:", 1)[0]
    assert "runs-on: ${{ matrix.runner }}" in linux
    assert "runner: ubuntu-24.04\n" in linux
    assert "runner: ubuntu-24.04-arm\n" in linux
    assert "arch: amd64" in linux
    assert "arch: arm64" in linux
    assert "artifact: dist-linux\n" in linux
    assert "artifact: dist-linux-arm64" in linux
    assert "runs-on: ubuntu-latest" not in linux
    assert "patchelf" in linux
    assert '--expect-arch "$EXPECT_ARCH"' in linux
    assert "uname -m" in linux
    assert "aarch64" in linux
    assert "x86-64" in linux
    assert "GNU_LIBC_VERSION" in linux
    assert "file -b" in linux
    assert "qemu" not in linux.lower()
    publish = workflow.split("  publish:", 1)[1]
    assert "name: dist-linux\n" in publish
    assert "name: dist-linux-arm64" in publish
