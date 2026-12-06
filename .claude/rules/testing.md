# Testing rules

A change is done when it's **shown to work on real input**, not when it compiles.

## How to run
- Everything in Docker. Backend: `docker compose run --rm app python -c "..."` or
  `... jobsmith <cmd>`. Frontend: Playwright from the `app` container against
  `http://dashboard:3000`.
- Prefer cheap checks: `limit=`, `descriptions=False`, `--only <slug>` so a
  verification is seconds, not a full crawl.

## What to cover
- **Connectors:** resolve + fetch a couple of postings from a real tenant; assert
  title/location/description are sane. Confirm pagination stops and errors are
  swallowed per-tenant.
- **Pipeline:** `jobsmith verify` marks the endpoint live; `jobsmith crawl --only` adds
  jobs; relevance/disqualifier behave.
- **Pure logic:** deterministic, network-free checks for scoring, `postdate`
  parsing, geocode normalization, tenant guessing.
- **API:** curl the endpoint, check JSON shape + representative values.
- **Dashboard:** assert rendered DOM/counts and **zero console/page errors**;
  verify the specific behavior changed (e.g. a filter narrows the list).

## Honesty
Report the actual commands and their real output. If something fails or was
skipped, say so explicitly — never imply verification that didn't happen.
