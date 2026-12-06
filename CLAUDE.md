# capexempt

Find and apply to jobs at **H-1B sponsors**, with **cap-exempt** employers
(universities, affiliated nonprofits, research institutes, national labs) flagged
and filterable. An autofill agent fills real ATS forms and stops for review
(or submits, if the user opted in). Python 3.12
/ FastAPI / SQLAlchemy on Postgres+pgvector, a Next.js 14 dashboard, and per-ATS
connectors — all in Docker. See `README.md` for how it works and why.

## Working in this repo
- **Everything runs in Docker.** Backend: `docker compose run --rm app capex <cmd>`
  or `... python -c "..."`. API = `web` (uvicorn `--reload`), UI = `dashboard`
  (`npm run dev`, hot-reload), data = `db`. Never run Python/npm on the host.
- **No migration tool** — schema changes go in the model *and* an idempotent
  `_ADDED_COLUMNS` entry in `db.py` (applied by `init_db()`). Use `/migrate`.
- **Prove changes on real input** (mostly live ATS APIs), not just compile. Use
  `/test`. Report the actual output.
- Git: never commit to the default branch (`master`) — branch first and open a PR
  (`/commit`, `/ship`).

## `.claude/` layout
- **agents/** — `backend`, `frontend`, `reviewer`, `tester`, `seo` subagents.
- **commands/** — `/build`, `/commit`, `/test`, `/migrate`, `/review`, `/pr`,
  `/ship`.
- **skills/** — `add-ats-connector` (the probe→verify→write→register→crawl flow).
- **rules/** — the standing engineering rules, imported below.

## Rules (always in effect)
@.claude/rules/backend.md
@.claude/rules/database.md
@.claude/rules/frontend.md
@.claude/rules/testing.md
@.claude/rules/documentation.md
@.claude/rules/seo.md
