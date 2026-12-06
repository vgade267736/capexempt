"""Browser-scrape connector for JS-rendered career sites with no JSON API.

Some ATSs — notably PageUp-backed custom front-ends like Columbia's
opportunities.columbia.edu — render their listings with JavaScript and expose no
usable JSON endpoint. For those we drive a headless browser, paginate via a
`?page=N` query param, and scrape the job anchors from the rendered DOM.

It's slower and more fragile than the JSON connectors, so it's opt-in per
employer via `ats_config` (an explicit listing URL + link pattern), never
guessed. It returns titles/locations/urls only — no descriptions — so relevance
is scored on the title alone for these employers.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urljoin

from .base import Connector, RawJob

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Runs in the page: return every anchor's text, href, and the text of its
# nearest row container (for a best-effort location).
_EXTRACT = """
() => Array.from(document.querySelectorAll('a')).map(a => {
  const row = a.closest('tr, li, article, [class*="job"], [class*="result"]');
  return {
    title: (a.textContent || '').trim(),
    href: a.getAttribute('href') || '',
    ctx: row ? (row.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 200) : '',
  };
})
"""

# US "City, ST" or "..., ST 12345" — pulled from the row text when present.
_LOC = re.compile(r"([A-Z][A-Za-z.\- ]+,\s*[A-Z]{2})(?:\s+\d{5})?")


class BrowserConnector(Connector):
    name = "browser"

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        from playwright.sync_api import sync_playwright

        url = config["url"]
        job_re = re.compile(config.get("job_re", r"/jobs?/"))
        exclude = re.compile(config.get("exclude_re", r"search|alert|saved|login|signin|register"), re.I)
        page_param = config.get("page_param", "page")
        max_pages = int(config.get("max_pages", 20))

        jobs: list[RawJob] = []
        seen: set[str] = set()

        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox"])
            page = browser.new_page(user_agent=UA)
            try:
                for n in range(1, max_pages + 1):
                    sep = "&" if "?" in url else "?"
                    target = f"{url}{sep}{page_param}={n}"
                    try:
                        page.goto(target, wait_until="networkidle", timeout=30000)
                        page.wait_for_timeout(1200)
                    except Exception:
                        break

                    rows = page.evaluate(_EXTRACT)
                    added = 0
                    for r in rows:
                        href, title = r.get("href", ""), (r.get("title") or "").strip()
                        if not href or not title or not job_re.search(href) or exclude.search(href):
                            continue
                        absurl = urljoin(target, href)
                        if absurl in seen:
                            continue
                        seen.add(absurl)
                        added += 1
                        loc = _LOC.search(r.get("ctx") or "")
                        jobs.append(RawJob(
                            external_id=absurl.rstrip("/").split("/")[-1],
                            title=title,
                            url=absurl,
                            location=loc.group(1) if loc else None,
                        ))
                        if limit and len(jobs) >= limit:
                            break
                    # A page with no new jobs means we've paged past the end.
                    if added == 0 or (limit and len(jobs) >= limit):
                        break
            finally:
                browser.close()

        if prescreen:
            jobs = [j for j in jobs if prescreen(j.title)]
        return jobs
