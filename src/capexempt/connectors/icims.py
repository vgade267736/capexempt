"""iCIMS — UCLA, Princeton, OHSU, UC Irvine, Battelle/PNNL, Einstein.

iCIMS ships in two generations, and the big cap-exempt sponsors are split
across both, so this connector speaks to each:

- **Career Sites (modern)** — UCLA, PNNL, UC Irvine. The branded careers domain
  (`jobs.ucla.edu`, `careers.pnnl.gov`) backs its UI with a clean JSON API,
  `GET /api/jobs?page=N`, that returns full descriptions, structured locations
  and posting dates inline. Preferred: one call per page, no per-job round trip.
  These tenants bot-block the classic scrape, so the API is also the *only* way
  in for them.

- **Classic** — OHSU, Einstein, Princeton. No JSON; the search page
  `careers-{x}.icims.com/jobs/search?pr=N` is server-rendered HTML we parse for
  job anchors, then fetch each posting's page for its description.

`resolve` figures out which generation an employer runs — trying the modern API
first — and records the mode so the crawl doesn't re-probe.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from .base import Connector, RawJob, html_to_text

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/json,application/xhtml+xml",
    "Accept-Encoding": "identity",
}
_JOB_HREF = re.compile(r"/jobs/\d+/[^/]+/job")
_GENERIC_ICIMS = re.compile(
    r"^(www|cdn\d*|i|images|community|careers|secure|login|connect|uploads|media)\.icims\.com$"
)
_ICIMS_HOST = re.compile(r"([a-z0-9][a-z0-9\-]*\.icims\.com)")
PAGE = 50
MAX_PAGES = 80


# ---- modern Career Sites JSON API --------------------------------------------

def _api_probe(client: httpx.Client, base: str) -> bool:
    try:
        r = client.get(f"https://{base}/api/jobs", params={"page": 1, "limit": 1, "internal": "false"})
    except httpx.HTTPError:
        return False
    if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
        return False
    try:
        return "jobs" in r.json()
    except ValueError:
        return False


def _api_fetch(base: str, limit, prescreen, descriptions) -> list[RawJob]:
    jobs: list[RawJob] = []
    with httpx.Client(headers=UA, timeout=30, follow_redirects=True) as client:
        page, total = 1, None
        while page <= MAX_PAGES:
            r = client.get(
                f"https://{base}/api/jobs",
                params={"page": page, "limit": PAGE, "internal": "false"},
            )
            r.raise_for_status()
            payload = r.json()
            if total is None:
                total = int(payload.get("totalCount") or 0)
            items = payload.get("jobs", [])
            if not items:
                break
            for it in items:
                d = it.get("data", it)
                title = (d.get("title") or "").strip()
                if not title or (prescreen and not prescreen(title)):
                    continue
                loc = d.get("full_location") or d.get("location_name") or ", ".join(
                    x for x in (d.get("city"), d.get("state")) if x
                )
                jobs.append(
                    RawJob(
                        external_id=str(d.get("req_id") or d.get("slug")),
                        title=title,
                        url=d.get("apply_url") or f"https://{base}/jobs/{d.get('slug')}",
                        location=loc or None,
                        description=html_to_text(d.get("description")) if descriptions else None,
                        posted_on=d.get("posted_date"),
                        remote=(d.get("location_type") or "").lower() == "remote",
                    )
                )
                if limit and len(jobs) >= limit:
                    return jobs
            page += 1
            if page * PAGE > (total or 0) + PAGE:
                break
    return jobs


# ---- classic HTML search page ------------------------------------------------

def _job_links(html: str, base: str) -> list[tuple[str, str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    out: list[tuple[str, str, str]] = []
    for a in soup.find_all("a", href=True):
        if not _JOB_HREF.search(a["href"]):
            continue
        title = re.sub(r"^(Requisition Title|Job Title)\s*", "", a.get_text(strip=True)).strip()
        if not title:
            continue
        url = urljoin(base, a["href"]).split("?")[0]
        m = re.search(r"/jobs/(\d+)/", url)
        out.append((m.group(1) if m else url, title, url))
    return out


def _discover_icims_hosts(domain: str, tenant: str | None) -> list[str]:
    """Branded classic hosts (`careers-ohsu.icims.com`) linked from the careers page."""
    slug = (domain or "").lower().replace("www.", "").split(".")[0]
    found: list[str] = []
    with httpx.Client(headers=UA, timeout=20, follow_redirects=True) as client:
        for page in (f"https://jobs.{domain}", f"https://careers.{domain}"):
            try:
                r = client.get(page)
            except httpx.HTTPError:
                continue
            if r.status_code == 200:
                for h in _ICIMS_HOST.findall(r.text):
                    if not _GENERIC_ICIMS.match(h) and h not in found:
                        found.append(h)
            if found:
                break
    found.sort(key=lambda h: (not h.startswith("careers-"), any(x in h for x in ("postdoc", "research", "internal")), h))
    guesses = [f"careers-{slug}.icims.com", f"{slug}.icims.com"]
    if tenant and "." not in tenant:
        guesses.insert(0, f"{tenant}.icims.com")
    return list(dict.fromkeys(found + guesses))


class ICIMSConnector(Connector):
    name = "icims"

    def _search(self, client: httpx.Client, host: str, page: int) -> httpx.Response:
        return client.get(
            f"https://{host}/jobs/search",
            params={"ss": 1, "in_iframe": 1, "pr": page},
        )

    def resolve(self, config: dict, employer: dict) -> dict | None:
        if config.get("mode"):
            return config
        domain = (employer.get("domain") or "").lower().replace("www.", "")

        # Prefer the modern JSON API on the branded careers domain.
        with httpx.Client(headers=UA, timeout=20, follow_redirects=True) as client:
            for base in (f"jobs.{domain}", f"careers.{domain}"):
                if _api_probe(client, base):
                    return {"mode": "api", "base": base}

        # Fall back to the classic server-rendered search page.
        with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
            for host in _discover_icims_hosts(domain, config.get("tenant")):
                try:
                    r = self._search(client, host, 0)
                except httpx.HTTPError:
                    continue
                if r.status_code == 200 and _job_links(r.text, str(r.url)):
                    real = httpx.URL(_job_links(r.text, str(r.url))[0][2]).host
                    return {"mode": "http", "host": real}
        return None

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        if config.get("mode") == "api" and config.get("base"):
            return _api_fetch(config["base"], limit, prescreen, descriptions)

        host = config.get("host")
        if not host:
            return []

        jobs: list[RawJob] = []
        seen: set[str] = set()
        with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
            for page in range(MAX_PAGES):
                try:
                    r = self._search(client, host, page)
                except httpx.HTTPError:
                    break
                if r.status_code != 200:
                    break
                added = 0
                for ext, title, url in _job_links(r.text, str(r.url)):
                    if url in seen:
                        continue
                    seen.add(url)
                    added += 1
                    if prescreen and not prescreen(title):
                        continue
                    jobs.append(RawJob(external_id=ext, title=title, url=url))
                    if limit and len(jobs) >= limit:
                        break
                if added == 0 or (limit and len(jobs) >= limit):
                    break

        if not descriptions:
            return jobs

        with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
            for job in jobs[: limit or len(jobs)]:
                if known and job.external_id in known:
                    # Already stored with its description: re-crawls only pay
                    # a request for postings they haven't seen.
                    job.extra["known"] = True
                    continue
                if describe and not describe(job.title):
                    job.extra["listing_only"] = True
                    continue
                try:
                    d = client.get(job.url, params={"in_iframe": 1})
                    if d.status_code != 200:
                        continue
                    soup = BeautifulSoup(d.text, "html.parser")
                    node = soup.select_one(".iCIMS_JobContent, .iCIMS_InfoMsg_Job, #jobDescription")
                    if node:
                        job.description = html_to_text(str(node))
                except httpx.HTTPError:
                    continue

        return jobs
