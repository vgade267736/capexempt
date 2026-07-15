"""Workday connector — the workhorse, since most universities run Workday.

Every Workday careers site is backed by an undocumented but stable JSON API:

    POST https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    GET  https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{externalPath}

The search endpoint paginates 20 at a time and returns an `externalPath` per
posting; the detail endpoint on that path returns the full HTML description and
the real apply URL. No scraping, no headless browser.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable

import httpx

from .base import Connector, RawJob, html_to_text

PAGE_SIZE = 20
HOSTS = ["wd1", "wd5", "wd3", "wd10", "wd12", "wd101", "wd103"]

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
}


def base_url(tenant: str, site: str, host: str) -> str:
    return f"https://{tenant}.{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"


def _post(tenant: str, site: str, host: str, client: httpx.Client) -> httpx.Response | None:
    try:
        return client.post(
            f"{base_url(tenant, site, host)}/jobs",
            json={"appliedFacets": {}, "limit": 1, "offset": 0, "searchText": ""},
            headers=HEADERS,
            timeout=15,
        )
    except httpx.HTTPError:
        return None


def probe(tenant: str, site: str, host: str, client: httpx.Client) -> int | None:
    """Posting count if this tenant/site/host triple is live, else None."""
    r = _post(tenant, site, host, client)
    if r is not None and r.status_code == 200:
        try:
            return r.json().get("total", 0)
        except ValueError:
            pass
    return None


# The API distinguishes its failure modes, which is what makes discovery cheap:
#   422 -> this tenant does not exist on this host
#   404 -> tenant exists on this host, but the site slug is wrong
#   200 -> both correct
# So we find the host with one throwaway probe, then brute-force site slugs
# against a tenant we already know is live, instead of searching host x site.
SENTINEL_SITE = "__capex_probe__"


def find_host(tenant: str, client: httpx.Client) -> str | None:
    """Which Workday shard hosts this tenant? None if the tenant doesn't exist."""
    for host in HOSTS:
        r = _post(tenant, SENTINEL_SITE, host, client)
        if r is not None and r.status_code == 404:
            return host
        time.sleep(0.15)
    return None


def site_candidates(tenant: str) -> list[str]:
    """Site slugs, ordered by how often they turn up in the wild."""
    t, up, cap = tenant.lower(), tenant.upper(), tenant.capitalize()
    return [
        "External", "Careers", up, cap, t,
        f"{up}_External", f"{cap}_Careers", f"{up}Careers", f"{cap}_External",
        "External_Careers", "ExternalCareers", "External_Career_Site",
        f"{t}-careers", f"{t}_careers", f"{cap}_Careers_External",
        "Search", "Staff", "Professional", "Jobs", "jobs", "careers",
        f"{up}_Careers", f"{cap}Careers", f"{cap}_Jobs", "Staff_Careers",
    ]


def find_site(tenant: str, host: str, client: httpx.Client) -> tuple[str, int] | None:
    """Brute-force the site slug on a known-live tenant/host. Returns (site, count)."""
    for site in site_candidates(tenant):
        total = probe(tenant, site, host, client)
        if total is not None:
            return (site, total)
        time.sleep(0.15)
    return None


# Words too generic to identify an employer: "Michigan State University" and
# "Mississippi State University" share everything except "michigan"/"mississippi".
GENERIC = {
    "university", "college", "institute", "school", "medical", "center", "centre",
    "state", "national", "research", "hospital", "health", "system", "the", "of",
    "and", "for", "science", "sciences", "technology", "foundation", "corporation",
    "laboratory", "laboratories", "academy", "association", "clinic", "children",
    "childrens", "community", "regional", "memorial", "public", "america",
    "american", "international", "global", "services", "group", "inc",
}


def identity_tokens(name: str) -> list[str]:
    """Distinctive lowercase tokens that should appear in this employer's postings."""
    words = re.findall(r"[a-z]+", name.lower())
    return [w for w in words if len(w) >= 5 and w not in GENERIC]


def validate(tenant: str, site: str, host: str, name: str, client: httpx.Client) -> bool:
    """Confirm a resolved endpoint really belongs to `name`.

    Guessed tenants collide with unrelated companies — "ms" looks like Michigan
    State but is actually a wealth-management firm. Without this check, one
    employer's postings get silently filed under another's. We sample a posting
    and require a distinctive token from the employer's name to appear in it.
    """
    tokens = identity_tokens(name)
    if not tokens:
        return True  # nothing distinctive to check against; don't block on it

    r = _post(tenant, site, host, client)
    if r is None or r.status_code != 200:
        return False
    try:
        postings = r.json().get("jobPostings", [])
    except ValueError:
        return False
    if not postings:
        return True  # no jobs to check; harmless either way

    path = postings[0].get("externalPath", "")
    blob = json.dumps(postings[:5]).lower()
    try:
        d = client.get(f"{base_url(tenant, site, host)}{path}", headers=HEADERS, timeout=15)
        if d.status_code == 200:
            blob += json.dumps(d.json()).lower()
    except (httpx.HTTPError, ValueError):
        pass

    return any(tok in blob for tok in tokens)


class WorkdayConnector(Connector):
    name = "workday"

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
    ) -> list[RawJob]:
        tenant, site, host = config["tenant"], config["site"], config.get("host", "wd1")
        root = base_url(tenant, site, host)
        # The public-facing URL differs from the API root (no /wday/cxs segment).
        public_root = f"https://{tenant}.{host}.myworkdayjobs.com/{site}"

        jobs: list[RawJob] = []
        with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as client:
            offset = 0
            total = None
            while True:
                r = client.post(
                    f"{root}/jobs",
                    json={
                        "appliedFacets": {},
                        "limit": PAGE_SIZE,
                        "offset": offset,
                        "searchText": "",
                    },
                )
                r.raise_for_status()
                payload = r.json()
                postings = payload.get("jobPostings", [])
                if not postings:
                    break

                # Workday reports the real `total` only on the first page and
                # sends total:0 on every page after it. Trusting the per-page
                # value silently truncates every crawl at 40 postings.
                if total is None:
                    total = payload.get("total", 0)

                for p in postings:
                    path = p.get("externalPath")
                    if not path:
                        continue
                    jobs.append(
                        RawJob(
                            external_id=(p.get("bulletFields") or [path])[0],
                            title=p.get("title", "").strip(),
                            url=f"{public_root}{path}",
                            location=p.get("locationsText"),
                            posted_on=p.get("postedOn"),
                            extra={"path": path},
                        )
                    )
                    if limit and len(jobs) >= limit:
                        break

                offset += PAGE_SIZE
                if (limit and len(jobs) >= limit) or offset >= total:
                    break
                time.sleep(0.3)  # be a good citizen

            # Descriptions require a second call per posting, so only spend one
            # on postings that survived the title prescreen.
            if prescreen:
                jobs = [j for j in jobs if prescreen(j.title)]

            if not descriptions:
                return jobs

            for job in jobs:
                try:
                    d = client.get(f"{root}{job.extra['path']}")
                    if d.status_code != 200:
                        continue
                    info = d.json().get("jobPostingInfo", {})
                    job.description = html_to_text(info.get("jobDescription"))
                    job.location = info.get("location") or job.location
                    if info.get("externalUrl"):
                        job.url = info["externalUrl"]
                    job.remote = "remote" in (job.location or "").lower()
                except (httpx.HTTPError, ValueError):
                    continue
                time.sleep(0.2)

        return jobs
