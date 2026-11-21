"""Local restore rehearsal (#429). Does not claim an sgp1 RTO."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from services.restore_drill import drill_sqlite


def test_sqlite_drill_restores_without_replacing_the_source(tmp_path: Path):
    source = tmp_path / "books.db"
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE customer (id INTEGER PRIMARY KEY, name TEXT)")
        conn.execute("INSERT INTO customer (name) VALUES ('Mill')")
        conn.commit()
    before = source.read_bytes()

    result = drill_sqlite(source)

    assert result.engine == "sqlite"
    assert result.integrity == "ok"
    assert result.objects >= 1
    assert result.restore_seconds >= 0
    assert result.dump_seconds >= 0
    assert source.read_bytes() == before
    assert not (tmp_path / "books.db.drill-dump").exists()
    assert not (tmp_path / "books.db.drill-restored").exists()
    with sqlite3.connect(source) as conn:
        assert conn.execute("SELECT name FROM customer").fetchone()[0] == "Mill"
