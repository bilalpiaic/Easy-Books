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
    src = dump = restored = None
    try:
        # sqlite3.connect() as a context manager commits; it does not close.
        # Close before unlink so Windows can delete the scratch files.
        src = sqlite3.connect(source)
        dump = sqlite3.connect(dump_path)
        started = time.perf_counter()
        src.backup(dump)
        dump.commit()
        dump_seconds = time.perf_counter() - started

        restored = sqlite3.connect(restored_path)
        restore_started = time.perf_counter()
        dump.backup(restored)
        integrity_row = restored.execute("PRAGMA integrity_check").fetchone()
        object_row = restored.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        integrity = str(integrity_row[0] if integrity_row else "")
        objects = int(object_row[0] if object_row else 0)
        restore_seconds = time.perf_counter() - restore_started
    finally:
        for conn in (src, dump, restored):
            if conn is not None:
                conn.close()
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
