"""Time a backup and a restore (#429).

The source database is never replaced. Scratch files are removed before return.
Production RPO is the dump interval (nightly until PITR is confirmed), not the
few seconds this rehearsal takes to copy a local file.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DrillResult:
    engine: str
    dump_seconds: float
    restore_seconds: float
    rpo_seconds: float
    integrity: str
    objects: int

    def as_dict(self) -> dict:
        return {
            "engine": self.engine,
            "dump_seconds": round(self.dump_seconds, 3),
            "restore_seconds": round(self.restore_seconds, 3),
            "rto_seconds": round(self.restore_seconds, 3),
            "rpo_seconds": round(self.rpo_seconds, 3),
            "integrity": self.integrity,
            "objects": self.objects,
        }


def drill_sqlite(source: Path) -> DrillResult:
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)
    dump_path = source.with_name(source.name + ".drill-dump")
    restored_path = source.with_name(source.name + ".drill-restored")
    try:
        started = time.perf_counter()
        with sqlite3.connect(source) as src, sqlite3.connect(dump_path) as dump:
            src.backup(dump)
        dump_seconds = time.perf_counter() - started

        restore_started = time.perf_counter()
        with sqlite3.connect(dump_path) as dump, sqlite3.connect(restored_path) as restored:
            dump.backup(restored)
            integrity = restored.execute("PRAGMA integrity_check").fetchone()[0]
            objects = int(restored.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0])
        restore_seconds = time.perf_counter() - restore_started
    finally:
        dump_path.unlink(missing_ok=True)
        restored_path.unlink(missing_ok=True)

    return DrillResult(
        engine="sqlite",
        dump_seconds=dump_seconds,
        restore_seconds=restore_seconds,
        rpo_seconds=dump_seconds,
        integrity=str(integrity),
        objects=objects,
    )
