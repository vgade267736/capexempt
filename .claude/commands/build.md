---
description: Build the Docker images and bring the stack up (db, web API, dashboard)
argument-hint: "[app|web|dashboard|all] (default all)"
allowed-tools: Bash
---

Build and run the jobsmith stack with Docker Compose. Target: `$ARGUMENTS`
(default: all services).

1. If the target involves images that changed dependencies (`pyproject.toml`/
   `Dockerfile` for `app`/`web`, `web/package.json` for `dashboard`), run
   `docker compose build <target>`. For a `dashboard` dependency change also
   recreate with `--renew-anon-volumes` so its `node_modules` volume refreshes.
2. Bring services up: `docker compose up -d db web dashboard` (or the requested
   subset). `db` must be healthy before `web`.
3. Verify: API at `http://localhost:8000/api/overview`, dashboard at
   `http://localhost:3000`. Report the health of each and tail logs for any
   startup error.

Do not run migrations or crawls here — that's `/migrate` and the `jobsmith` CLI.
