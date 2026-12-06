# Contributing

Thanks for helping. jobsmith is a Python 3.12 / FastAPI / SQLAlchemy backend on
Postgres + pgvector, a Next.js 14 dashboard, and one connector per job platform, all run in
Docker. `README.md` explains how it works and why; read the "How it works" and "Coverage"
sections before changing discovery or a connector.

## Development setup

```bash
docker compose up -d --build
docker compose run --rm app jobsmith --help
```

- **Everything runs in Docker.** Backend commands: `docker compose run --rm app jobsmith <cmd>`
  or `... python -c "..."`. The API (`web`) reloads on save; the dashboard (`dashboard`)
  hot-reloads. Don't install or run the Python or Node code on your host.
- **No migration tool.** A new column goes in the SQLAlchemy model *and* in `_ADDED_COLUMNS`
  in `db.py`; `init_db()` adds missing columns. A model-only change silently does nothing
  on an existing database.
- Dependencies are pinned twice, in `pyproject.toml` and the `Dockerfile`'s `pip install`
  list. Update both, then `docker compose build app`.

## Rules the code follows

These are why the project behaves well on other people's sites; changes that break them
won't be merged.

- **Verify the real API before writing a parser.** Probe a live site and read the actual
  response; never code a connector against a guessed schema. Prefer documented JSON APIs,
  then sitemaps and JSON-LD, and drive a browser only when there is nothing else.
- **Obey robots.txt** (with `jobsmith.robots.Robots`, not `urllib.robotparser`), send the
  honest user agent, pace requests, and treat a 429 or a bot check as a refusal: back off,
  never work around it. No CAPTCHA solving, no proxy rotation, no browser-impersonating
  user agents.
- **Identity-check every endpoint.** A live job board is not proof it is the right
  employer's board; see the `ms` / Michigan State story in the README.
- **A crawl costs the listing plus one request per *new* posting.** Honour `known`,
  `prescreen` and `describe`, bound pagination, and mark truncated listings.
- **Keep the evidence trail.** An employer's cap-exempt category, confidence and evidence
  change together; a curated classification is never overwritten by an import.
- **Comments say why, not what**: the constraint, the quirk, the failure it prevents.

## Proving a change

A change is done when it is shown working on real input, not when it compiles. Include
the commands you ran and their real output in the pull request:

- Connectors: resolve and fetch a few postings from a live site; check titles, locations
  and descriptions look right, and that errors in one site don't stop the crawl.
- API: call the endpoint and check the JSON.
- Dashboard: load the page (Playwright from the `app` container against
  `http://dashboard:3000` works) and check for zero console errors.

Use a throwaway database for anything that writes (`CREATE DATABASE jobsmith_test`, then
`-e DATABASE_URL=postgresql+psycopg://jobsmith:jobsmith@db:5432/jobsmith_test`).

## Pull requests

Work on a branch and open a pull request against the default branch. Keep it to one change, update
`README.md` when behaviour a user would notice changes, and never commit anything from
`data/` except `employers.yaml` and `profile.example.yaml`: the rest is personal.

By contributing you agree that your contribution is licensed under the
[GNU AGPL-3.0](LICENSE).
