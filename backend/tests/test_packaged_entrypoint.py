"""Phase 2 — packaged entrypoint: migrations build the schema to head."""
import importlib
from pathlib import Path

from sqlalchemy import create_engine, inspect, text


def test_migrations_bring_empty_db_to_head(tmp_path, monkeypatch):
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import local_config
    importlib.reload(local_config)
    import run_packaged
    importlib.reload(run_packaged)
    run_packaged.migrate()  # alembic upgrade head against the temp SQLite
    eng = create_engine(f"sqlite:///{local_config.sqlite_path()}")
    tables = set(inspect(eng).get_table_names())
    # Core + Sprint 7-14 tables exist purely from the migration chain.
    assert {"account", "invoice", "creditnote", "debitnote", "customeradvance"} <= tables


def test_migrate_from_voucher_series_revision(tmp_path, monkeypatch):
    """Client 3.1.2 DBs are stuck at 9ea44fbcd894; the next rev imports voucher_backfill."""
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import local_config
    importlib.reload(local_config)
    import run_packaged
    importlib.reload(run_packaged)

    from alembic.config import Config
    from alembic import command

    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{local_config.sqlite_path()}")
    command.upgrade(cfg, "9ea44fbcd894")

    eng = create_engine(f"sqlite:///{local_config.sqlite_path()}")
    with eng.connect() as conn:
        ver = conn.execute(text("select version_num from alembic_version")).scalar_one()
    assert ver == "9ea44fbcd894"

    run_packaged.preload_alembic_runtime_modules()
    command.upgrade(cfg, "a1b2c3d4e5f6")
    with eng.connect() as conn:
        ver = conn.execute(text("select version_num from alembic_version")).scalar_one()
    assert ver == "a1b2c3d4e5f6"
