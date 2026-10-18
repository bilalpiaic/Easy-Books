"""Tests for run_packaged.backup_db version-aware backup logic."""
from pathlib import Path
import pytest


from run_packaged import backup_db, write_last_version, _configure_windows_stdio


def test_backup_skipped_when_no_db(tmp_path):
    """No DB file → no backup created, returns None."""
    db = tmp_path / "database.db"
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is None


def test_backup_skipped_on_same_version(tmp_path):
    """DB exists but version unchanged → no backup."""
    db = tmp_path / "database.db"
    db.write_text("fake db")
    (tmp_path / ".last-app-version").write_text("2.6.0")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is None


def test_backup_created_on_version_change(tmp_path):
    """DB exists and version has changed → backup created."""
    db = tmp_path / "database.db"
    db.write_text("fake db content")
    (tmp_path / ".last-app-version").write_text("2.5.0")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result is not None
    assert result == tmp_path / "database.db.bak-2.6.0"
    assert result.exists()
    assert result.read_text() == "fake db content"
    assert db.exists()          # original untouched


def test_backup_created_on_first_install(tmp_path):
    """DB exists but no .last-app-version file → backup on first update."""
    db = tmp_path / "database.db"
    db.write_text("data")
    result = backup_db(db, tmp_path, "2.6.0")
    assert result == tmp_path / "database.db.bak-2.6.0"
    assert result.exists()


def test_write_last_version(tmp_path):
    write_last_version(tmp_path, "2.6.0")
    assert (tmp_path / ".last-app-version").read_text() == "2.6.0"


def test_write_last_version_overwrites(tmp_path):
    (tmp_path / ".last-app-version").write_text("2.5.0")
    write_last_version(tmp_path, "2.6.0")
    assert (tmp_path / ".last-app-version").read_text() == "2.6.0"


def test_app_version_reads_version_file(monkeypatch, tmp_path):
    """_app_version() reads VERSION from the bundle dir."""
    import run_packaged
    (tmp_path / "VERSION").write_text("3.1.4")
    monkeypatch.setattr(run_packaged, "_bundle_dir", lambda: tmp_path)
    assert run_packaged._app_version() == "3.1.4"


def test_app_version_fallback_when_no_version_file(monkeypatch, tmp_path):
    """_app_version() returns 'dev' when VERSION file is absent."""
    import run_packaged
    monkeypatch.setattr(run_packaged, "_bundle_dir", lambda: tmp_path)
    assert run_packaged._app_version() == "dev"


def test_run_packaged_print_statements_are_cp1252_safe():
    """Windows desktop spawn uses cp1252; a '→' in print() exits the frozen exe."""
    text = Path(__file__).resolve().parents[1].joinpath("run_packaged.py").read_text(encoding="utf-8")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("print(") or stripped.startswith("print ("):
            stripped.encode("cp1252")


def test_configure_windows_stdio_allows_arrow_on_cp1252(monkeypatch):
    import io
    import sys
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict", line_buffering=True))
    _configure_windows_stdio()
    print("Backed up DB \u2192 x", flush=True)
    sys.stdout.buffer.seek(0)
    assert b"Backed up DB" in sys.stdout.buffer.getvalue()
