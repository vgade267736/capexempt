---
description: Apply a database schema change (this project has no migration tool — columns are added idempotently in init_db)
argument-hint: "<what to change, e.g. 'add employer.founded_year int'>"
allowed-tools: Bash, Read, Edit, Grep
---

Apply the schema change: `$ARGUMENTS`.

This project has **no Alembic/migration framework**. Schema evolves through the
SQLAlchemy models plus idempotent `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
statements in `init_db()`. Follow `.claude/rules/database.md`.

Steps:

1. Add/adjust the column on the model in `src/jobsmith/db.py` (correct
   `Mapped[...] mapped_column(...)` type; import the SQLAlchemy type if new).
2. Add a `(table, column, SQL type)` entry to `_ADDED_COLUMNS` in `db.py` so
   **existing** databases get the column too. `init_db()` runs
   `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` only for columns that are actually
   missing, under a 5s `lock_timeout`, because even a no-op `ALTER` takes an
   exclusive lock and froze the API behind a running crawl.
   `create_all` only creates missing *tables*, never new columns.
3. Apply it: `docker compose run --rm app python -c "from jobsmith.db import init_db; init_db()"`.
4. Verify the column exists and is the right type (query `information_schema.columns`
   or select the attribute on a row).
5. If a value needs backfilling, add/point to a `jobsmith` command that populates it
   (as `jobsmith geocode` does for lat/lng), and run it.

Report the DDL applied and the verification result.
