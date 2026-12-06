# Database rules (SQLAlchemy 2.0 / Postgres + pgvector)

Applies to `src/jobsmith/db.py` and anything touching the schema or queries.

## No migration tool
This project has **no Alembic**. Schema changes are made in two places together:
1. The declarative model (`Mapped[...] = mapped_column(...)`).
2. A `(table, column, SQL type)` entry in `_ADDED_COLUMNS` (db.py); `init_db()`
   issues `ALTER TABLE <t> ADD COLUMN IF NOT EXISTS <c> <TYPE>` only for missing
   columns, under a short `lock_timeout`.

`Base.metadata.create_all` only creates missing **tables**, never new columns on
an existing table — so a model-only change silently fails on the live DB. Always
add the matching `_ADDED_COLUMNS` entry. Use `/migrate`.

## Models
- `Employer` is a **classifier with an evidence trail**, not a lookup: keep
  `exempt_category`, `exempt_confidence`, `exempt_evidence` coherent on any write.
- Preserve the source layering: the DOL LCA import provides breadth + LCA data; the
  seed overlay adds ATS hints and `citizenship_risk`. Don't clobber a verified
  `ats_config`/`ats_verified_at` with a guess.

## Queries & writes
- Use the `session()` context manager; commit deliberately, roll back on error so
  one failure doesn't poison a batch (see `ingest_all`).
- Case-insensitive matching for user-supplied text (city/name) via `ilike` — the
  source data has inconsistent casing (`NEW YORK` vs `New York`).
- Backfill new derived columns with a dedicated `jobsmith` command (pattern:
  `jobsmith geocode`), not ad-hoc one-offs.
