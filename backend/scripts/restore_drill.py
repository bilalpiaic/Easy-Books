"""Run a local backup/restore rehearsal and print RTO/RPO.

    cd backend && PYTHONPATH=. uv run python -m scripts.restore_drill --sqlite /path/to/database.db

This does not create the DigitalOcean app and does not touch the source file
except to read it. Scratch copies are deleted. Record the printed numbers in
the host restore note after repeating the drill against the sgp1 backup.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from services.restore_drill import drill_sqlite


def main() -> None:
    parser = argparse.ArgumentParser(description="Time a SQLite backup and restore")
    parser.add_argument("--sqlite", required=True, help="Path to a SQLite database file")
    args = parser.parse_args()
    result = drill_sqlite(Path(args.sqlite))
    print(json.dumps(result.as_dict(), indent=2))
    if result.integrity != "ok":
        raise SystemExit(f"integrity check failed: {result.integrity}")


if __name__ == "__main__":
    main()
