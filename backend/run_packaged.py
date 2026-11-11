"""Packaged entrypoint: migrate the user's DB forward, then serve the API.

Used by the desktop build (PyInstaller). Unlike dev (which uses create_all),
packaged installs run Alembic so new COLUMNS on existing tables reach upgraded
users — create_all only ever adds new tables.
"""
import os
import shutil
import sys
from pathlib import Path


def _configure_windows_stdio() -> None:
    """Windows consoles default to cp1252. A single '→' in print() crashes the
    frozen exe (UnicodeEncodeError) before uvicorn binds — the desktop shell
    then reports 'backend exited before it was ready (code 1)'.
    """
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    os.environ.setdefault("PYTHONUTF8", "1")
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
            continue
        except (AttributeError, OSError, ValueError):
            pass
        buf = getattr(stream, "buffer", None)
        if buf is None:
            continue
        try:
            import io
            wrapped = io.TextIOWrapper(
                buf, encoding="utf-8", errors="replace", line_buffering=True
            )
            setattr(sys, name, wrapped)
        except (OSError, ValueError, AttributeError):
            pass


def _bundle_dir() -> Path:
    # PyInstaller sets sys._MEIPASS to the unpacked bundle; else the source dir.
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _app_version() -> str:
    """Read the bundled app version from the VERSION file written by prepare-resources."""
    version_file = _bundle_dir() / "VERSION"
    if version_file.exists():
        return version_file.read_text().strip()
    return "dev"


def backup_db(db_path: Path, data_dir: Path, version: str) -> Path | None:
    """Copy database.db → database.db.bak-<version> when the app version has changed.

    Skips if the DB doesn't exist (first install) or the version is unchanged.
    Returns the backup path if a backup was created, None otherwise.
    """
    if not db_path.exists():
        return None
    last_version_file = data_dir / ".last-app-version"
    last_version = last_version_file.read_text().strip() if last_version_file.exists() else ""
    if version == last_version:
        return None
    backup_path = db_path.parent / f"database.db.bak-{version}"
    shutil.copy2(db_path, backup_path)
    return backup_path


def write_last_version(data_dir: Path, version: str) -> None:
    try:
        (data_dir / ".last-app-version").write_text(version)
    except OSError:
        pass


# First-party modules Alembic env.py / version scripts import at runtime.
# Those files ship as DATA, so PyInstaller cannot see the imports unless we
# mention them from this entrypoint. 3.1.2 died with:
#   ModuleNotFoundError: No module named 'services.voucher_backfill'
_ALEMBIC_RUNTIME_MODULES: tuple[str, ...] = (
    "local_config",
    "models",
    "services.app_runtime",
    "services.rls",
    "services.rls_catalog",
    "services.voucher_backfill",
)


def preload_alembic_runtime_modules() -> None:
    """Static imports PyInstaller Analysis can follow into the frozen archive.

    Keep each name as a real `import` statement (not importlib with a variable)
    or the freeze will drop the module again.
    """
    import local_config as _local_config  # noqa: F401
    import models as _models  # noqa: F401
    import services.app_runtime as _app_runtime  # noqa: F401
    import services.rls as _rls  # noqa: F401
    import services.rls_catalog as _rls_catalog  # noqa: F401
    import services.voucher_backfill as _voucher_backfill  # noqa: F401


def preload_tiktoken_encodings() -> None:
    """Register tiktoken encodings without pkgutil plugin discovery.

    tiktoken 0.13 finds cl100k_base via pkgutil.iter_modules(tiktoken_ext).
    Frozen 3.1.5 had Plugins found: [] so `import litellm` raised ValueError
    after migrate+autoseed. Pre-populate ENCODING_CONSTRUCTORS from the
    openai_public plugin (a real import so Analysis freezes it) before
    routers/ai_chat.py pulls in LiteLLM.
    """
    try:
        import tiktoken.registry as registry
        import tiktoken_ext.openai_public as openai_public
        constructors = dict(openai_public.ENCODING_CONSTRUCTORS)
        if registry.ENCODING_CONSTRUCTORS is None:
            registry.ENCODING_CONSTRUCTORS = constructors
        else:
            registry.ENCODING_CONSTRUCTORS.update(constructors)
    except Exception as exc:
        print(f"[packaged] tiktoken encodings not preloaded: {exc}", flush=True)


def migrate() -> None:
    preload_alembic_runtime_modules()
    from alembic.config import Config
    from alembic import command
    from local_config import sqlite_path
    bundle = _bundle_dir()
    cfg = Config(str(bundle / "alembic.ini"))
    cfg.set_main_option("script_location", str(bundle / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite_path()}")
    command.upgrade(cfg, "head")


def dispatch_cli(argv: list[str] | None = None) -> str | int:
    """Field tools on the frozen exe, or ``serve`` for the normal desktop boot.

    ``easybooks-backend.exe --extend-trial`` / ``--expire-trial`` /
    ``--activate-license`` / ``--deactivate-license`` skip migrate and uvicorn
    so the bats next to Easy-Books.exe can rewrite the desktop books folder
    (``%APPDATA%\\easy-books-desktop``) without binding :8000.
    """
    args = list(sys.argv if argv is None else argv)
    if len(args) > 1 and args[1] in ("--extend-trial", "extend-trial"):
        from scripts.extend_trial import main as extend_main
        return extend_main(args[2:])
    if len(args) > 1 and args[1] in ("--expire-trial", "expire-trial"):
        from scripts.expire_trial import main as expire_main
        return expire_main(args[2:])
    if len(args) > 1 and args[1] in ("--activate-license", "activate-license"):
        from scripts.activate_license import main as activate_main
        return activate_main(args[2:])
    if len(args) > 1 and args[1] in ("--deactivate-license", "deactivate-license"):
        from scripts.deactivate_license import main as deactivate_main
        return deactivate_main(args[2:])
    return "serve"


def main() -> None:
    _configure_windows_stdio()
    os.environ.setdefault("APP_ENV", "local")
    os.environ.setdefault("EB_STANDALONE", "true")  # 15-day demo-login trial
    os.environ.setdefault("SEED_DEMO", "true")  # auto-load demo on first install; SEED_DEMO=false for clean
    os.environ.setdefault("SCHEMA_BOOTSTRAP", "alembic")  # lifespan skips create_all
    # Frozen installs are often offline. LiteLLM still needs the bundled
    # model_prices JSON either way; skip the GitHub fetch at import.
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "true")

    tool = dispatch_cli()
    if tool != "serve":
        sys.exit(int(tool))

    preload_tiktoken_encodings()

    from local_config import data_dir as get_data_dir, sqlite_path
    _data_dir = get_data_dir()
    _db_path = Path(sqlite_path())
    _version = _app_version()

    backup_path = backup_db(_db_path, _data_dir, _version)
    if backup_path:
        print(f"[migrate] Backed up DB -> {backup_path}", flush=True)

    try:
        migrate()
    except Exception as exc:
        loc = f"\nBackup: {backup_path}" if backup_path else ""
        print(f"[migrate] FATAL: Migration failed: {exc}{loc}", flush=True)
        sys.exit(1)

    write_last_version(_data_dir, _version)

    # Pin the 15-day clock BEFORE autoseed. Demo tenants carry created_at dates
    # ~two fiscal years back; using those as the trial start locks a first install.
    from services.standalone_trial import start_trial_clock, trial_days
    started = start_trial_clock()
    if started is not None:
        print(
            f"[trial] {trial_days()}-day window starts {started.date().isoformat()}",
            flush=True,
        )

    # First-run only: load the demo companies BEFORE serving. autoseed is guarded
    # (skips once any user exists) so updates never re-seed.
    from scripts.autoseed_demo import main as autoseed_demo
    try:
        autoseed_demo()
    except Exception as exc:
        print(f"[autoseed] demo load failed (non-fatal): {exc}", flush=True)

    import uvicorn
    from main import app
    # Frozen (PyInstaller) must not spawn a reloader or extra workers — those
    # re-exec the .exe and never bind, which looks like a startup timeout.
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8000")),
        reload=False,
        log_config=None,
    )


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
