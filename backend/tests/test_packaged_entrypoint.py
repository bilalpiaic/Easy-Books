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


def _alembic_cfg(sqlite_url: str):
    from alembic.config import Config

    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url)
    return cfg


def test_migrate_from_voucher_series_revision(tmp_path, monkeypatch):
    """Client 3.1.2 DBs are stuck at 9ea44fbcd894; the next rev imports voucher_backfill."""
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import local_config
    importlib.reload(local_config)
    import run_packaged
    importlib.reload(run_packaged)

    from alembic import command

    cfg = _alembic_cfg(f"sqlite:///{local_config.sqlite_path()}")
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


_SAAS_TENANT_COLS = (
    "plan",
    "max_users",
    "max_documents",
    "storage_quota_mb",
    "is_suspended",
    "trial_ends_at",
    "stripe_customer_id",
    "stripe_subscription_id",
    "subscription_status",
)


def _insert_historical_tenant(conn) -> int:
    """Insert a tenant using only columns that exist on the connection."""
    cols = {c["name"] for c in inspect(conn).get_columns("tenant")}
    values = {"name": "Client Co"}
    defaults = {
        "base_currency": "USD",
        "business_model": "simple",
        "enabled_modules": '["base"]',
        "module_meta": "{}",
        "cost_method": "wavg",
        "created_at": "2026-01-01 00:00:00",
    }
    for key, val in defaults.items():
        if key in cols:
            values[key] = val
    keys = ", ".join(values)
    binds = ", ".join(f":{k}" for k in values)
    conn.execute(text(f"INSERT INTO tenant ({keys}) VALUES ({binds})"), values)
    tid = conn.execute(text("SELECT id FROM tenant WHERE name = :n"), {"n": "Client Co"}).scalar_one()
    conn.commit()
    return int(tid)


def test_voucher_backfill_without_tenant_plan_column(tmp_path, monkeypatch):
    """3.1.3: historical DBs have a tenant row but not tenant.plan yet (0041 is later)."""
    monkeypatch.setenv("EB_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import local_config
    importlib.reload(local_config)
    import run_packaged
    importlib.reload(run_packaged)

    from alembic import command

    cfg = _alembic_cfg(f"sqlite:///{local_config.sqlite_path()}")
    command.upgrade(cfg, "9ea44fbcd894")

    eng = create_engine(f"sqlite:///{local_config.sqlite_path()}")
    with eng.connect() as conn:
        present = {c["name"] for c in inspect(conn).get_columns("tenant")}
        # 0001_baseline create_all() plants *current* columns. Strip the SaaS
        # ones so this matches a real 3.1.0 desktop DB stuck at 9ea44fbcd894.
        for idx in inspect(conn).get_indexes("tenant"):
            idx_cols = set(idx.get("column_names") or [])
            if idx_cols & set(_SAAS_TENANT_COLS) and idx.get("name"):
                conn.execute(text(f'DROP INDEX IF EXISTS "{idx["name"]}"'))
        for col in _SAAS_TENANT_COLS:
            if col in present:
                conn.execute(text(f'ALTER TABLE tenant DROP COLUMN "{col}"'))
        conn.commit()
        remaining = {c["name"] for c in inspect(conn).get_columns("tenant")}
        assert "plan" not in remaining
        tenant_id = _insert_historical_tenant(conn)
        txn_cols = {c["name"] for c in inspect(conn).get_columns("transaction")}
        txn = {
            "tenant_id": tenant_id,
            "date": "2026-01-15",
            "jv_number": "JV-1",
            "voucher_type": "JV",
        }
        if "created_at" in txn_cols:
            txn["created_at"] = "2026-01-15 00:00:00"
        if "is_reversed" in txn_cols:
            txn["is_reversed"] = 0
        keys = ", ".join(txn)
        binds = ", ".join(f":{k}" for k in txn)
        conn.execute(text(f'INSERT INTO "transaction" ({keys}) VALUES ({binds})'), txn)
        conn.commit()

    run_packaged.preload_alembic_runtime_modules()
    command.upgrade(cfg, "a1b2c3d4e5f6")

    with eng.connect() as conn:
        ver = conn.execute(text("select version_num from alembic_version")).scalar_one()
        assert ver == "a1b2c3d4e5f6"
        assert "plan" not in {c["name"] for c in inspect(conn).get_columns("tenant")}
        row = conn.execute(
            text(
                'SELECT jv_number, voucher_type, legacy_jv_number FROM "transaction"'
            )
        ).one()
        assert row[0] == "JV-000001"
        assert row[1] == "JV"
        assert row[2] == "JV-1"
        marker = conn.execute(
            text(
                "SELECT value FROM settings WHERE tenant_id = :t "
                "AND key = 'voucher_backfill_done'"
            ),
            {"t": tenant_id},
        ).scalar_one()
        assert marker == "true"

    command.upgrade(cfg, "head")
    with eng.connect() as conn:
        assert "plan" in {c["name"] for c in inspect(conn).get_columns("tenant")}
        # Live ORM must now be able to load the historical tenant.
        from sqlmodel import Session, select
        from models import Tenant

        with Session(eng) as session:
            loaded = session.exec(select(Tenant)).all()
        assert len(loaded) == 1
        assert loaded[0].name == "Client Co"
