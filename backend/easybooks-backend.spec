# PyInstaller one-dir spec for the Easy-Books backend.
#
# Build:  cd backend && uv run pyinstaller easybooks-backend.spec
# Output: backend/dist/easybooks-backend/  (run the easybooks-backend[.exe] inside)
#
# The entry point is run_packaged.py, which runs `alembic upgrade head`
# against EB_DATA_DIR's SQLite file and then serves uvicorn on 127.0.0.1:8000.
# Alembic loads env.py + the migration scripts at RUNTIME via importlib, so the
# whole `alembic/` tree (plus alembic.ini) ships as DATA, not as imports.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

# SPECPATH is set by PyInstaller when it execs this file.
try:
    _spec_dir = SPECPATH  # noqa: F821
except NameError:
    _spec_dir = os.path.dirname(os.path.abspath(__file__))


def _walk_local_package(package: str) -> list[str]:
    """Every submodule on disk, not only what collect_submodules can import.

    Alembic version scripts ship as DATA and import app modules at runtime.
    3.1.2 crashed on `services.voucher_backfill` because nothing in the
    run_packaged import graph referenced it, and collect_submodules missed it.
    """
    found = set(collect_submodules(package))
    root = os.path.join(_spec_dir, package.replace(".", os.sep))
    if not os.path.isdir(root):
        return sorted(found)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__" and not d.startswith(".")]
        rel = os.path.relpath(dirpath, _spec_dir)
        pkg = rel.replace(os.sep, ".")
        if "__init__.py" in filenames:
            found.add(pkg)
        for fn in filenames:
            if fn.endswith(".py") and fn != "__init__.py" and not fn.startswith("test"):
                found.add(f"{pkg}.{fn[:-3]}")
    return sorted(found)


# ── Data files (read at runtime, not import-analysed) ───────────────────────
datas = [("alembic.ini", "."), ("alembic", "alembic")]
if os.path.isdir("templates"):          # Jinja2 invoice template for the PDF route
    datas.append(("templates", "templates"))
if os.path.isfile("VERSION"):           # written by prepare-resources before pyinstaller runs
    datas.append(("VERSION", "."))
# env.py does sys.path.insert(MEIPASS) then `from services...`. Keep the
# first-party packages as files so those imports resolve even if PYZ misses one.
if os.path.isdir("services"):
    datas.append(("services", "services"))
if os.path.isdir("scripts"):
    datas.append(("scripts", "scripts"))
for fn in sorted(os.listdir(_spec_dir)):
    if fn.startswith("models") and fn.endswith(".py"):
        datas.append((fn, "."))

# 3.1.4: `import litellm` (routers/ai_chat.py) reads
# model_prices_and_context_window_backup.json via importlib.resources. That
# file is package DATA, so Analysis dropped it and the frozen exe crashed
# AFTER a successful migrate + autoseed. Include every JSON under litellm
# (tokenizer + price map; ~5MB) — not the full 30MB proxy/guardrail tree.
datas += collect_data_files("litellm", includes=["**/*.json"])
try:
    datas += copy_metadata("litellm")
except Exception:
    pass

# ── Hidden imports ──────────────────────────────────────────────────────────
# uvicorn (lifespan/loop/protocol plugins), sqlmodel, the JWT + crypto stacks,
# and our own local packages — routers/services are mounted via explicit imports
# in main.py, but collecting them wholesale guards against any lazy import.
hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("sqlmodel")
    + collect_submodules("passlib")
    + collect_submodules("jose")          # python-jose: jwt + backends
    + collect_submodules("alembic")       # config/command + script runtime
    + _walk_local_package("routers")
    + _walk_local_package("services")
    + _walk_local_package("scripts")       # seed_demo + autoseed_demo (first-run demo load)
    + collect_submodules("weasyprint")    # PDF engine (native libs via contrib hook)
    + [
        "models",
        "models_telecom",
        "models_healthcare",
        "models_weaving",
        "models_spinning",
        "models_textile_processing",
        "models_weighbridge",
        "models_pos",
        "models_plc",
        "models_ecommerce",
        "main",
        "run_packaged",
        "local_config",
        "services.voucher_backfill",
        "services.app_runtime",
        "db",
        "auth",
        "bcrypt",
        "email.mime.multipart",
        "email.mime.text",
        "anyio",
        "multiprocessing",
    ]
)

a = Analysis(
    ["run_packaged.py"],
    pathex=["."],
    datas=datas,
    hiddenimports=hiddenimports,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="easybooks-backend",
    console=True,
)
coll = COLLECT(exe, a.binaries, a.datas, name="easybooks-backend")
