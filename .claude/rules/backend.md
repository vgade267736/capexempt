# Backend rules (Python / FastAPI / connectors)

Applies to everything under `src/jobsmith/`.

## Environment
- Python 3.12, run **only** in Docker: `docker compose run --rm app jobsmith <cmd>`
  or `... python -c "..."`. Never invoke on the host.
- Dependencies are pinned in **both** `pyproject.toml` and the `Dockerfile`'s
  explicit `pip install` list — update both, then `docker compose build app`.

## Connectors (`connectors/`)
- One class per ATS, subclass `Connector`, return `RawJob`. Register in
  `connectors/__init__.py`.
- **Verify the real API before writing a parser.** Probe a live tenant and read
  the actual response shape; never code against a guessed schema.
- **Prefer JSON/documented APIs.** Scrape HTML (or drive a browser) only when
  there is no API. When a token/session is required, mint it once (browser) and
  replay over HTTP.
- Implement `resolve(config, employer)` when an endpoint needs discovery/
  completion; return the enriched config to persist, or `None` if not found.
- **Identity-check** every resolved endpoint against the employer's name/domain —
  a live board is not proof it's the right employer's board.
- **Bound pagination** and stop at the reported total. Wrap network calls and
  JSON parsing so one bad tenant can't kill the crawl.
- Gate description fetches behind the title `prescreen` and honor
  `descriptions=False` for fast, listing-only runs.
- Accept `known` (external ids already stored with a description) and skip the
  per-posting fetch for those, marking the RawJob `extra["known"] = True`. A
  re-crawl must cost the listing plus one request per *new* posting.
- Accept `describe` (title -> bool) and store postings it rejects listing-only
  (`extra["listing_only"] = True`); offer `fetch_one(config, url, external_id)`
  if the platform can fetch one posting, so the background pass can describe them.
- Return `Postings` and set `truncated` when a server cap cut the listing, so
  closed-posting detection skips that crawl.
- Never try to get past a bot check (raise, don't retry), and send an honest
  user agent. A 429 from the first request is a refusal too: leave that site out.
- Check robots.txt with `jobsmith.robots.Robots` (RFC 9309), never
  `urllib.robotparser`: it takes the first match, ignores wildcards and turns
  Google's `Disallow: /?` into `Disallow: /`.
- A site read as sitemap + one page per posting should subclass
  `JsonLdConnector` and override `_urls`/`_read` (see `apple.py`, `google.py`),
  which keeps the robots check, pacing, slug prescreen, `known`, `describe`
  and the per-crawl page budget in one place.

## API (`api.py`)
- Endpoints return plain JSON dicts/lists. Keep list endpoints lean (no
  descriptions in map/overview payloads).
- Filtering/search that a UI needs over a capped list belongs **server-side** as
  query params, filtered in SQL.

## Style
- Match the surrounding code. Comments explain *why* (a constraint, a gotcha),
  never *what*. Keep the evidence-trail / classifier framing intact.
