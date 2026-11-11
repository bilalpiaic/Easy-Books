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
    assert "taskkill.exe" in text
    assert "System32" in text
    assert 'spawn("taskkill"' not in text
    assert "killSidecars" in text
    assert "_sidecarsKilled" in text


def test_nsis_installer_kills_stale_easybooks_processes():
    nsh = ROOT / "desktop" / "build" / "installer.nsh"
    yml = (ROOT / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    text = nsh.read_text(encoding="utf-8")
    assert "customInit" in text
    assert "Easy-Books.exe" in text
    assert "easybooks-backend.exe" in text
    assert "include: installer.nsh" in yml or "include: installer.nsh" in yml.replace('"', "")
    assert "extraFiles" in yml
    assert "Extend_Trial.bat" in yml
    assert "Expire_Trial.bat" in yml
    assert "Activate_License.bat" in yml
    assert "Deactivate_License.bat" in yml
    assert "customInstall" in text
    assert "Extend Trial" in text
    assert "Activate License" in text
    assert "Deactivate License" in text
    assert "customUnInstall" in text


def test_desktop_field_trial_bats_charge_appdata_not_home_easy_books():
    """After Setup.exe the bats live next to Easy-Books.exe, not docs\\."""
    build = ROOT / "desktop" / "build"
    extend = (build / "Extend_Trial.bat").read_text(encoding="utf-8")
    expire = (build / "Expire_Trial.bat").read_text(encoding="utf-8")
    for text in (extend, expire):
        assert r"%APPDATA%\easy-books-desktop" in text
        assert r"resources\backend\easybooks-backend.exe" in text
        assert 'EB_DATA_DIR=%APPDATA%\\easy-books-desktop' in text
        assert "scripts.extend_trial" not in text
        assert "scripts.expire_trial" not in text
    assert "--extend-trial" in extend
    assert "EB_EXTEND_TRIAL_PASSWORD" in extend
    assert "AsSecureString" in extend
    assert "--expire-trial" in expire
    assert "--yes" in expire
    assert "EXPIRE" in expire


def test_desktop_license_bats_charge_appdata_not_home_easy_books():
    """Setup.exe activate/deactivate must hit the desktop books folder."""
    build = ROOT / "desktop" / "build"
    activate = (build / "Activate_License.bat").read_text(encoding="utf-8")
    deactivate = (build / "Deactivate_License.bat").read_text(encoding="utf-8")
    for text in (activate, deactivate):
        assert r"%APPDATA%\easy-books-desktop" in text
        assert r"resources\backend\easybooks-backend.exe" in text
        assert 'EB_DATA_DIR=%APPDATA%\\easy-books-desktop' in text
        assert r"%USERPROFILE%\.easy-books" not in text
        assert "scripts.activate_license" not in text
        assert "scripts.deactivate_license" not in text
    assert "--activate-license" in activate
    assert "EB_LICENSE_TOKEN" in activate
    assert "EB_LICENSE_PLAN" in activate
    assert "--deactivate-license" in deactivate
    assert "--yes" in deactivate
    assert "DEACTIVATE" in deactivate


def test_desktop_app_icon_replaces_electron_default():
    """Windows/mac installers use the brushed-gold EB mark, not Electron's atom."""
    png = ROOT / "desktop" / "build" / "icon.png"
    ico = ROOT / "desktop" / "build" / "icon.ico"
    yml = (ROOT / "desktop" / "electron-builder.yml").read_text(encoding="utf-8")
    main = MAIN.read_text(encoding="utf-8")
    assert png.is_file()
    assert png.stat().st_size > 20_000
    header = png.read_bytes()[:16]
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    # IHDR width/height at bytes 16-23 of the file (8 sig + 8 chunk hdr)
    import struct
    raw = png.read_bytes()
    width, height = struct.unpack(">II", raw[16:24])
    assert width >= 512 and height >= 512
    assert ico.is_file()
    assert ico.stat().st_size > 20_000
    assert "icon: build/icon.png" in yml
    assert "build/icon.png" in yml
    assert "appIconPath" in main
    assert "icon: appIconPath()" in main
    assert "loadSplash" in main
    assert "loadFile" in main
    assert "process.resourcesPath" in main
    splash = ROOT / "desktop" / "build" / "splash.html"
    assert splash.is_file()
    html = splash.read_text(encoding="utf-8")
    assert 'src="icon.png"' in html
    assert "file://" not in html
    assert "from: build/icon.png, to: icon.png" in yml
    assert "from: build/icon.ico, to: icon.ico" in yml
    assert "from: build/splash.html, to: splash.html" in yml
    # Regression: data: HTML + file:// into app.asar does not paint the mark.
    assert "pathToFileURL" not in main
    # Brushed-gold EB: warm metal field, transparent corners, no matrix-green fill.
    from PIL import Image
    im = Image.open(png).convert("RGBA")
    golds = greens = 0
    px = im.load()
    step = max(1, im.size[0] // 128)
    for y in range(0, im.size[1], step):
        for x in range(0, im.size[0], step):
            r, g, b, a = px[x, y]
            if a > 200 and r > g > b and r > 120 and (r - b) > 30:
                golds += 1
            if a > 200 and g > r + 20 and g > b + 20 and g > 30:
                greens += 1
    assert golds > 200, f"icon.png is missing brushed-gold pixels ({golds})"
    assert greens < 10, f"icon.png still has matrix-rain green pixels ({greens})"
    assert px[0, 0][3] == 0 and px[im.size[0] - 1, 0][3] == 0
    web = Image.open(ROOT / "frontend" / "public" / "icons" / "icon-512.png").convert("RGBA")
    assert web.size == (512, 512)
    assert web.getpixel((0, 0))[3] == 0
    wr, wg, wb, wa = web.getpixel((web.size[0] // 2, web.size[1] // 2))
    assert wa == 255 and wr > wg > wb and wr > 120


def test_app_logo_used_on_login_and_topnav():
    """Login family + top-left chrome render the shared EB mark."""
    frontend = ROOT / "frontend" / "src"
    logo = (frontend / "components" / "AppLogo.tsx").read_text(encoding="utf-8")
    assert 'src="/icons/icon-512.png"' in logo
    surfaces = [
        frontend / "app" / "login" / "page.tsx",
        frontend / "app" / "signup" / "page.tsx",
        frontend / "app" / "forgot-password" / "page.tsx",
        frontend / "app" / "reset-password" / "page.tsx",
        frontend / "components" / "StandaloneTrialLock.tsx",
        frontend / "components" / "TopNav.tsx",
    ]
    for path in surfaces:
        text = path.read_text(encoding="utf-8")
        assert "AppLogo" in text, path.name
        assert "from \"@/components/AppLogo\"" in text or "from '@/components/AppLogo'" in text


def test_run_packaged_does_not_reload_when_frozen():
    text = (ROOT / "backend" / "run_packaged.py").read_text(encoding="utf-8")
    assert "multiprocessing.freeze_support" in text
    assert "reload=False" in text
    assert "import services.voucher_backfill" in text
    assert "preload_tiktoken_encodings" in text
    assert "tiktoken_ext.openai_public" in text
    assert "start_trial_clock" in text
    assert "dispatch_cli" in text
