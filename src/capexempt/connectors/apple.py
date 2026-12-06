"""Apple (jobs.apple.com): its sitemap for the listing, each posting's page for
the details.

There is no JSON API to call without a session, and job pages carry no
JobPosting JSON-LD. But the US-English sitemap lists every US posting
(`/en-us/details/{id}/{slug}`, ~4,500 in Dec 2026), and each posting page
embeds its full record as React Router hydration data
(`window.__staticRouterHydrationData`, `loaderData.jobDetails.jobsData`):
title, summary, description, both qualification lists, locations, dates.

The crawl loop, the slug prescreen, `known`, `describe` and the per-crawl page
budget come from the JSON-LD connector; only the URL list and the page parser
differ. jobs.apple.com serves no robots.txt (it redirects to a not-found
page), which the standard reads as no restrictions; pacing stays at one
request a second regardless.
"""

from __future__ import annotations

import json
import re

from .base import RawJob, html_to_text
from .jsonld import JsonLdConnector, _Site

BASE = "https://jobs.apple.com"
SITEMAP = f"{BASE}/sitemap/sitemap-jobs-en-us.xml"
_HYDRATION = re.compile(r"window\.__staticRouterHydrationData\s*=\s*JSON\.parse\((\".*?\")\);", re.S)


def job_record(html: str) -> dict | None:
    m = _HYDRATION.search(html)
    if not m:
        return None
    try:
        data = json.loads(json.loads(m.group(1)))
        return data["loaderData"]["jobDetails"]["jobsData"]
    except (ValueError, KeyError, TypeError):
        return None


class AppleConnector(JsonLdConnector):
    name = "apple"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        if (employer.get("domain") or "").lower().removeprefix("www.") != "apple.com":
            return None
        return {"base": BASE, "sitemaps": [SITEMAP]}

    def _urls(self, site: _Site, config: dict) -> list[str]:
        r = site.get((config.get("sitemaps") or [SITEMAP])[0])
        if not r or r.status_code != 200:
            return []
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
        return list(dict.fromkeys(u for u in locs if "/details/" in u))

    def _read(self, site: _Site, job: RawJob) -> bool:
        r = site.get(job.url)
        if not r or r.status_code != 200:
            return False
        rec = job_record(r.text)
        if not rec or not rec.get("postingTitle"):
            return False
        parts = [rec.get("jobSummary"), rec.get("description")]
        for key, label in (("minimumQualifications", "Minimum qualifications"),
                           ("preferredQualifications", "Preferred qualifications")):
            if rec.get(key):
                parts.append(f"{label}:\n{rec[key]}")
        job.title = rec["postingTitle"].strip()
        job.description = "\n\n".join(html_to_text(p) or "" for p in parts if p).strip()
        # "Cupertino" alone reads as unknown to the US-only filter; spell
        # out state and country when the record has them.
        locs = []
        for l in rec.get("locations") or []:
            if not isinstance(l, dict):
                continue
            bits = [l.get("city"), l.get("stateProvince"), l.get("countryName")]
            locs.append(", ".join(b for b in bits if b) if l.get("city") else (l.get("name") or l.get("countryName")))
        locs = [l for l in locs if l]
        job.location = " / ".join(dict.fromkeys(locs))[:300] or None
        job.remote = bool(rec.get("homeOffice"))
        job.posted_on = (rec.get("postDateInGMT") or rec.get("postingDateMeta") or "")[:10] or None
        job.extra["team"] = ", ".join(rec.get("teamNames") or [])
        return True
