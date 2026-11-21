# Restore drill (issue #429)

The acceptance number is the restore of the **sgp1** managed database, written on [#429](https://github.com/bilalpiaic/Easy-Books/issues/429) after the app exists. This tool times a local SQLite copy so the same steps are rehearsed before that.

The source file is only read. Scratch copies are deleted.

```bash
cd backend
PYTHONPATH=. uv run python -m scripts.restore_drill --sqlite /path/to/database.db
```

Printed fields:

- `restore_seconds` — RTO for this copy (restore only).
- `dump_seconds` — how long the backup took.
- `rpo_seconds` — age of that fresh dump. On the host, RPO is the nightly dump interval until PITR is on, plus the time since the last successful dump.
- `integrity` — SQLite `PRAGMA integrity_check` on the restored copy. Must be `ok`.

Repeat against Postgres with `pg_dump -Fc` and `pg_restore` into a scratch database, then `SELECT 1`. Drop the scratch database. Do not restore over the primary.

Local rehearsal on 21 Nov 2026, 1,000-row SQLite file (20,480 bytes), not the sgp1 database:

- dump 0.001s, restore 0.001s, integrity `ok`, 1 schema object
- RPO of that fresh dump was 0.001s. Host RPO stays the nightly interval until PITR is confirmed.

Record the host result as:

- RTO: minutes from "start restore" to `/api/health/ready` on the recovered database.
- RPO: age of the dump or the PITR target used.
- Date, who ran it, and the database name.
