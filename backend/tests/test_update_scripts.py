"""First `./update.sh` after a script install must succeed.

Simulates the post-install working tree (installer lockfile drift, untracked
`.next` / `.node`, optional missing upstream) and runs the real update.sh
against a stub install-and-run.sh so we never build the app.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUB_INSTALLER = """\
#!/usr/bin/env bash
printf '%s\\n' "$*" > .stub-args
echo STUB_OK
exit 0
"""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, text=True,
    )


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@test.local")
    _git(repo, "config", "user.name", "Test")


def _write_tracked_tree(repo: Path) -> None:
    (repo / "backend").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / "public").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / "src" / "app" / "(dashboard)").mkdir(parents=True, exist_ok=True)
    (repo / "mobile").mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "update.sh", repo / "update.sh")
    (repo / "install-and-run.sh").write_text(STUB_INSTALLER)
    (repo / "update.ps1").write_text('Write-Host "stub"\n')
    (repo / "install-and-run.ps1").write_text('Write-Host "stub"\n')
    (repo / "backend" / "uv.lock").write_text("version = 1\n")
    (repo / "frontend" / "public" / "version.json").write_text('{"version":"1.0.0"}\n')
    (repo / "frontend" / "package-lock.json").write_text('{"lockfileVersion":3}\n')
    (repo / "package-lock.json").write_text('{"lockfileVersion":3}\n')
    (repo / "mobile" / "package-lock.json").write_text('{"lockfileVersion":3}\n')
    (repo / "frontend" / "src" / "app" / "(dashboard)" / "layout.tsx").write_text(
        "export default function Layout(){return null}\n"
    )
    (repo / "README.md").write_text("hello\n")
    os.chmod(repo / "update.sh", os.stat(repo / "update.sh").st_mode | stat.S_IEXEC)
    os.chmod(repo / "install-and-run.sh", os.stat(repo / "install-and-run.sh").st_mode | stat.S_IEXEC)


def _dirt_like_first_install(repo: Path) -> None:
    """What install-and-run can leave behind before the first update."""
    (repo / "backend" / "uv.lock").write_text("version = 1\nlocally-resolved\n")
    (repo / "frontend" / "public" / "version.json").write_text(
        '{"version":"1.0.0","commit":"deadbeef"}\n'
    )
    (repo / "frontend" / "package-lock.json").write_text(
        '{"lockfileVersion":3,"local":true}\n'
    )
    (repo / "frontend" / ".next").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / ".next" / "built").write_text("untracked\n")
    (repo / ".node").mkdir(parents=True, exist_ok=True)
    (repo / ".node" / "node").write_text("fake\n")


def _run_update_sh(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", str(repo / "update.sh"), *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
    )


def _prepare_clone(tmp_path: Path, *, depth: bool = False) -> tuple[Path, Path]:
    upstream = tmp_path / "upstream"
    _init_repo(upstream)
    _write_tracked_tree(upstream)
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-q", "-m", "initial")

    local = tmp_path / "local"
    clone = ["clone", "-q"]
    if depth:
        clone += ["--depth", "1"]
    clone += [str(upstream), str(local)]
    _git(tmp_path, *clone)
    _git(local, "config", "user.email", "test@test.local")
    _git(local, "config", "user.name", "Test")
    return upstream, local


def test_first_update_after_install_when_already_current(tmp_path):
    """Right after install, origin/main is already checked out.

    update.sh must succeed despite installer drift and must NOT force
    --rebuild (the just-built UI is current).
    """
    _, local = _prepare_clone(tmp_path)
    _dirt_like_first_install(local)

    result = _run_update_sh(local)
    assert result.returncode == 0, result.stderr + result.stdout
    assert "STUB_OK" in result.stdout
    stub = (local / ".stub-args").read_text()
    assert "--rebuild" not in stub
    # Drift discarded; untracked install artifacts remain.
    assert "locally-resolved" not in (local / "backend" / "uv.lock").read_text()
    assert (local / "frontend" / ".next" / "built").is_file()


def test_first_update_after_install_pulls_new_commits_with_drift(tmp_path):
    """Shallow bootstrap clone + lockfile drift + upstream commits."""
    upstream, local = _prepare_clone(tmp_path, depth=True)
    _dirt_like_first_install(local)

    (upstream / "README.md").write_text("hello\nnew feature\n")
    (upstream / "backend" / "uv.lock").write_text("version = 2\n")
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-q", "-m", "bump")

    result = _run_update_sh(local)
    assert result.returncode == 0, result.stderr + result.stdout
    assert (local / "README.md").read_text() == "hello\nnew feature\n"
    assert (local / "backend" / "uv.lock").read_text() == "version = 2\n"
    assert (local / ".stub-args").read_text().strip() == "--rebuild"


def test_first_update_after_install_without_upstream_tracking(tmp_path):
    """Some installs leave main with no @{u}; fall back to origin/main."""
    upstream, local = _prepare_clone(tmp_path)
    _dirt_like_first_install(local)
    unset = _git(local, "branch", "--unset-upstream")
    assert unset.returncode == 0, unset.stderr

    (upstream / "README.md").write_text("hello\nextra\n")
    _git(upstream, "add", ".")
    _git(upstream, "commit", "-q", "-m", "extra")

    result = _run_update_sh(local)
    assert result.returncode == 0, result.stderr + result.stdout
    assert (local / "README.md").read_text() == "hello\nextra\n"
    tracking = _git(local, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    assert tracking.returncode == 0, tracking.stderr
    assert tracking.stdout.strip() == "origin/main"


def test_update_sh_rebuild_flag_forces_rebuild_when_current(tmp_path):
    _, local = _prepare_clone(tmp_path)
    result = _run_update_sh(local, "--rebuild")
    assert result.returncode == 0, result.stderr + result.stdout
    assert (local / ".stub-args").read_text().strip() == "--rebuild"
