---
name: add-ats-connector
description: Add a new ATS connector to jobsmith (iCIMS, Oracle, Cornerstone, Taleo, SuccessFactors, etc.). Use when an employer's job board runs on a platform we don't yet crawl, or to make a detected-but-uncrawlable platform live.
---

# Adding an ATS connector

jobsmith crawls employers per ATS platform. A connector turns one platform's job
board into `RawJob`s. Follow this order — the recurring failure is writing a
parser against a **guessed** API shape instead of the real one.

## 1. Find the real endpoint (probe first, code later)
Pick a real employer already detected on this platform (`Employer.ats == '<plat>'`,
look at `ats_config`). Then probe from inside the container:

- Try the documented/JSON API first: `docker compose run --rm app python -c "import httpx; ..."`.
- If the site is a JS SPA, drive Playwright and **watch the network** for the JSON
  call its UI makes (this is how the iCIMS `/api/jobs` and Cornerstone
  `us.api.csod.com/rec-job-search/external/jobs` endpoints were found). Capture
  the request URL, method, headers (auth token?), and body.
- Distinguish failure modes to discover tenants/sites cheaply (Workday's 404 vs
  422; Oracle's `*.fa.*.oraclecloud.com` host + `CX_n` scraped from the careers
  page).

**Dump the exact response shape** (field names for id/title/location/date/
description, the total-count field, the pagination param) before writing parsing
code.

## 2. Write the connector
Create `src/jobsmith/connectors/<platform>.py`, subclass `Connector`:

- `fetch(config, limit, prescreen, descriptions)` → `list[RawJob]`. Bound
  pagination, stop at the reported total, wrap network/JSON in try/except so one
  bad tenant can't kill the crawl. Gate description fetches behind `prescreen` and
  honor `descriptions=False`.
- Implement `resolve(config, employer)` if the endpoint needs discovery/
  completion (host, site id, careers domain, minted token). Return the enriched
  config to persist, or `None`. **Identity-check** the resolved endpoint against
  the employer before trusting it.
- If auth is a per-session token minted client-side, mint it once with Playwright,
  capture the token + request template, then replay pages over `httpx`.

## 3. Register and wire
- Add the class to `REGISTRY` in `connectors/__init__.py`.
- `verify_connectors` (in `registry.py`) already calls `resolve` then a `limit=1`
  fetch and persists a working config + `ats_verified_at` — no extra wiring needed
  for non-Workday platforms.

## 4. Verify and crawl
```
docker compose run --rm app python -c "..."          # isolated resolve+fetch on 2-3 tenants
docker compose run --rm app jobsmith verify             # persist endpoints, mark live
docker compose run --rm app jobsmith crawl --only <slug> # fetch + score
```
Confirm titles/locations/descriptions are real and coverage went up.

## 5. Document
Update the README's connector paragraph (what platform, how it's cracked, which
sponsors it lights up) and note remaining resisters honestly.

## Reference: connectors already built
Workday, Greenhouse, Lever, SmartRecruiters, Oracle Recruiting Cloud, iCIMS
(modern JSON API + classic HTML), Cornerstone (token replay), plus a generic
browser scraper. Queued/HTML-only: Taleo, SuccessFactors.
