"""Google (google.com/about/careers): its jobs sitemap for the listing, each
posting's page for the details.

robots.txt lets `*` read individual job pages but not the paginated search
(`/jobs/results?page=`), so the listing comes from the sitemap
(`/about/careers/applications/jobs/sitemap.xml`, ~3,000 postings worldwide in
Dec 2026, linked as careers.google.com URLs that redirect to google.com).

Job pages carry no JSON-LD. The posting is in the page's first
`AF_initDataCallback` block (`ds:0`) as a positional array. Positions observed
Dec 2026: 0 id, 1 title, 3 responsibilities (html), 4 qualifications (html),
7 company (Google, YouTube, DeepMind...), 9 locations, 10 about the job (html),
12 created [epoch seconds, nanos]. Positional data can shift without notice,
so every field is type-checked and a page that doesn't fit is skipped, never
guessed at.
"""

from __future__ import annotations

import datetime as dt
import json
import re

from .base import RawJob, html_to_text
from .jsonld import JsonLdConnector, _Site

BASE = "https://www.google.com"
SITEMAP = f"{BASE}/about/careers/applications/jobs/sitemap.xml"
JOB_URL = BASE + "/about/careers/applications/jobs/results/{}"
# The sitemap also lists postings for other Alphabet companies (Waymo, Verily)
# that hire under their own names and LCA filings; only these belong to Google.
GOOGLE_COMPANIES = ["Google", "YouTube", "DeepMind", "Google DeepMind", "Fitbit", "Google Fiber"]
_DS0 = re.compile(r"AF_initDataCallback\(\{key: 'ds:0'.*?data:(.*?), sideChannel", re.S)


def _at(arr: list, i: int, kind: type):
    v = arr[i] if len(arr) > i else None
    return v if isinstance(v, kind) else None


def _html(arr: list, i: int) -> str:
    v = _at(arr, i, list)
    return (html_to_text(v[1]) or "") if v and len(v) > 1 and isinstance(v[1], str) else ""


def job_record(html: str) -> dict | None:
    m = _DS0.search(html)
    if not m:
        return None
    try:
        job = json.loads(m.group(1))[0]
    except (ValueError, IndexError, TypeError):
        return None
    if not isinstance(job, list) or not _at(job, 1, str):
        return None
    locs = []
    for loc in _at(job, 9, list) or []:
        if isinstance(loc, list) and loc and isinstance(loc[0], str):
            locs.append(loc[0])
    created = _at(job, 12, list)
    posted = None
    if created and isinstance(created[0], int):
        posted = dt.datetime.fromtimestamp(created[0], tz=dt.timezone.utc).date().isoformat()
    sections = [("", _html(job, 10)), ("Responsibilities:\n", _html(job, 3)), ("", _html(job, 4))]
    return {
        "id": _at(job, 0, str),
        "title": job[1].strip(),
        "company": _at(job, 7, str),
        "locations": locs,
        "posted": posted,
        "description": "\n\n".join(h + t for h, t in sections if t).strip(),
    }


class GoogleConnector(JsonLdConnector):
    name = "google"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        if (employer.get("domain") or "").lower().removeprefix("www.") != "google.com":
            return None
        return {"base": BASE, "sitemaps": [SITEMAP], "companies": config.get("companies") or GOOGLE_COMPANIES}

    def _urls(self, site: _Site, config: dict) -> list[str]:
        r = site.get((config.get("sitemaps") or [SITEMAP])[0])
        if not r or r.status_code != 200:
            return []
        out = []
        # Rewritten to the google.com address they redirect to: one request
        # per posting instead of two.
        for u in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text):
            m = re.search(r"/jobs/results/(\d+-[\w-]+)", u)
            if m:
                out.append(JOB_URL.format(m.group(1)))
        return list(dict.fromkeys(out))

    def _site(self, client, config) -> _Site:
        # Per crawl, not on the connector: one instance serves parallel crawls.
        site = super()._site(client, config)
        site.companies = {c.lower() for c in config.get("companies") or GOOGLE_COMPANIES}
        return site

    def _read(self, site: _Site, job: RawJob) -> bool:
        r = site.get(job.url)
        if not r or r.status_code != 200:
            return False
        rec = job_record(r.text)
        if not rec or not rec["description"]:
            return False
        if (rec["company"] or "Google").lower() not in site.companies:
            return False
        job.title = rec["title"]
        job.description = rec["description"]
        job.location = " / ".join(dict.fromkeys(rec["locations"]))[:300] or None
        job.remote = "remote" in (job.location or "").lower()
        job.posted_on = rec["posted"]
        job.extra["company"] = rec["company"]
        return True
