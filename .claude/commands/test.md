---
description: Verify recent changes end-to-end (backend live checks + dashboard smoke test)
argument-hint: "[area: connectors|api|map|employers|all]"
allowed-tools: Bash, Read, Grep, Glob
---

Verify that recent changes actually work. Area: `$ARGUMENTS` (default: infer from
what changed via `git diff`).

Follow `.claude/rules/testing.md`. Everything runs in Docker.

- **Connectors / pipeline:** resolve + fetch a couple of postings from a real
  tenant with a fast path (`limit=2`), and assert titles/locations/descriptions
  look right. Exercise `jobsmith verify` / `jobsmith crawl --only <slug>` where relevant.
- **API:** curl the affected `/api/*` endpoint(s) and check the JSON shape and a
  couple of representative values.
- **Dashboard:** drive `http://dashboard:3000` with Playwright from the `app`
  container; assert on rendered DOM/counts and zero console/page errors.
- **Pure logic:** run deterministic `python -c` checks (scoring, date parsing,
  geocode normalization) with no network.

Report exactly what you ran and the real output. Surface any failure loudly.
