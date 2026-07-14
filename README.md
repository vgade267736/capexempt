# capexempt

Find and apply to jobs at cap-exempt H-1B employers — universities, university-affiliated
nonprofits, research institutes and national labs, which are exempt from the H-1B lottery
and can file petitions year-round.

## Quick start

```bash
docker compose up -d db
docker compose run --rm app capex import-ellis        # ~2,350 employers + LCA data
docker compose run --rm app capex seed                # curated overlay: ATS hints, clearance flags
docker compose run --rm app capex discover --top 250  # resolve live job boards
docker compose run --rm app capex crawl               # fetch + score postings
docker compose up -d web                              # http://localhost:8000
```

## How it works

**There is no authoritative list of cap-exempt employers.** USCIS decides exemption
per-petition, not from a published registry. So the employer table is a *classifier* with an
evidence trail, not a lookup — every employer carries a category (the four prongs of
8 CFR 214.2(h)(8)(iii)(F)), a confidence score, and the reasoning behind both.

Two sources are layered:

- **Ellis directory** (`import-ellis`) — ~2,350 employers with FEIN, NAICS, web domain, and
  crucially `lca_filings`. An employer that is cap-exempt on paper but has never filed a
  Labor Condition Application is a dead end; this is the field that separates the two.
- **`data/employers.yaml`** (`seed`) — a hand-curated overlay carrying what Ellis doesn't
  know: known ATS endpoints, and the `citizenship_risk` flag for labs like Sandia and
  Lincoln Lab, where cap-exempt status is irrelevant because the work needs a clearance.

**Jobs come from ATS APIs, not scraping.** Universities overwhelmingly run Workday, which
backs every careers site with a stable JSON API. Greenhouse and Lever (used by the research
nonprofits) publish documented public job-board APIs. No headless browser anywhere.

Discovery exploits a quirk: the Workday API distinguishes its failure modes — `422` means the
tenant isn't on this shard, `404` means the tenant exists but the site slug is wrong. So we
locate an employer's shard with one cheap probe, then brute-force site slugs against a tenant
already known to be live, instead of searching the whole host × site grid.

Every resolved endpoint is then **identity-checked**. A live job board is not the same thing
as *this employer's* job board: an early version derived the tenant `ms` from "Michigan State
University", and `ms` turned out to be a live Workday tenant belonging to a wealth-management
firm — so Michigan State, Mississippi State and Montana State all silently resolved to a
stranger's postings. Endpoints must now prove they belong to the employer before we trust them.

## Status

Working: employer registry, Workday/Greenhouse/Lever connectors, endpoint discovery,
relevance scoring, sponsorship disqualifier, job feed, apply queue.

Next: resume tailoring against a fact bank, and Playwright-assisted autofill.

## A note on "one-click apply"

Full auto-submit isn't the goal and mostly isn't achievable: Workday requires per-tenant
accounts and email verification, and auto-submission violates most ATS terms. What this is
built toward is **one click → tailored resume → form filled → you review → you submit**,
which turns a 20-minute application into about 30 seconds.
