"""desktop/main.js must drain sidecar pipes and surface startup failures."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "desktop" / "main.js"


def test_desktop_main_exists():
    assert MAIN.is_file()


def test_desktop_main_drains_stdout_and_stderr():
    text = MAIN.read_text(encoding="utf-8")
    assert "child.stdout" in text
    assert "child.stderr" in text
    assert "PYTHONHOME" in text
    assert "PYTHONUNBUFFERED" in text
    assert "PYTHONIOENCODING" in text
    assert "PYTHONUTF8" in text
    assert "sidecar.log" in text
    assert "windowsHide" in text
    assert "failDetail" in text
    assert "backend exited before it was ready" in text
    assert "LITELLM_LOCAL_MODEL_COST_MAP" in text
    # 3.1.4 dialog showed Alembic INFO instead of the FileNotFoundError tail.
    assert 'lastIndexOf("Traceback")' in text
    assert "FileNotFoundError" in text
    # 3.1.6: leftover sidecars held 8000/3000 (WinError 10048 / EADDRINUSE).
    assert "freeStaleSidecars" in text
    assert "listenerPids" in text
    assert "isOurSidecarExe" in text
    assert "easybooks-backend" in text
    assert "EADDRINUSE" in text
    assert "Errno 10048" in text
    assert "requestSingleInstanceLock" in text
    assert "taskkill" in text
    assert "killSidecars" in text


def test_nsis_installer_kills_stale_easybooks_processes():
    nsh = ROOT / "desktop" / "build" / "installer.nsh"
    yml = (ROOT / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    text = nsh.read_text(encoding="utf-8")
    assert "customInit" in text
    assert "Easy-Books.exe" in text
    assert "easybooks-backend.exe" in text
    assert "include: installer.nsh" in yml or "include: installer.nsh" in yml.replace('"', "")


def test_run_packaged_does_not_reload_when_frozen():
    text = (ROOT / "backend" / "run_packaged.py").read_text(encoding="utf-8")
    assert "multiprocessing.freeze_support" in text
    assert "reload=False" in text
    assert "import services.voucher_backfill" in text
    assert "preload_tiktoken_encodings" in text
    assert "tiktoken_ext.openai_public" in text
