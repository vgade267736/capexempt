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

from .base import Connector, Postings, RawJob, html_to_text

PAGE_SIZE = 20
HOSTS = ["wd1", "wd5", "wd3", "wd10", "wd12", "wd101", "wd103"]

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    # Honest client name. A desktop-Chrome string here was dishonest and
    # likely counterproductive: bot checks compare it with the TLS
    # fingerprint, and Python's doesn't look like Chrome's.
    "User-Agent": "jobsmith/0.1 (personal job-search tool)",
}

# Request pacing lives in ratelimit.WORKDAY (shared across crawl threads).
# Waits after a 429/503 when the response carries no usable Retry-After.
BACKOFF = (5, 15, 30)
# Workday serves at most this many postings for one query, reports `total`
# as exactly this when there are more, and past it quietly serves early pages
# again. Measured Dec 2026: Leidos said 2,000 while its job-family facet
# summed to 2,331; Michaels said 2,000 of 3,938.
CAP = 2000
# Single-valued facets that partition a listing (each posting in exactly one
# value), tried in order to split a capped query into slices under CAP.
SPLIT_FACETS = ["jobFamilyGroup", "jobFamilies", "timeType", "workerSubType"]
_US = re.compile(r"united states|^usa?$", re.I)


class BotChallenge(RuntimeError):
    """The tenant sits behind a Cloudflare bot check; waiting won't help."""


def _request(client: httpx.Client, method: str, url: str, **kw) -> httpx.Response:
    """One call through the shared Workday budget.

    A 429 halves the budget's rate. A short `Retry-After` (up to 30 s) is
    waited out, twice at most; a longer one, or a third 429, raises Throttled
    so the crawl moves this tenant to the next cycle instead of stalling a
    worker for minutes. A 429 with `cf-mitigated: challenge` is a Cloudflare
    bot check, not a rate limit: one crawl sat on Visa for ten hours treating
    it as one, so it fails fast."""
    from ..ratelimit import WORKDAY, Throttled

    for attempt in range(3):
        WORKDAY.acquire()
        r = client.request(method, url, **kw)
        if r.headers.get("cf-mitigated") == "challenge":
            raise BotChallenge(f"{httpx.URL(url).host} is behind a Cloudflare bot check")
        if r.status_code not in (429, 503):
            WORKDAY.success()
            return r
        WORKDAY.throttled()
        try:
            wait = float(r.headers.get("Retry-After", "") or BACKOFF[attempt])
        except ValueError:
            wait = BACKOFF[attempt]
        if wait > 30 or attempt == 2:
            raise Throttled(f"{httpx.URL(url).host} is rate-limiting us; retry next cycle")
        time.sleep(wait)
    raise Throttled(f"{httpx.URL(url).host} is rate-limiting us")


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
SENTINEL_SITE = "__jobsmith_probe__"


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


def _leaf_facets(payload: dict) -> dict[str, list[dict]]:
    """{facetParameter: [values with id, descriptor, count]}, walking nested
    groups (locationCountry sits inside locationMainGroup)."""
    out: dict[str, list[dict]] = {}

    def walk(facet):
        vals = facet.get("values") or []
        if vals and all("id" in v for v in vals):
            out[facet.get("facetParameter", "")] = vals
        for v in vals:
            if v.get("facetParameter") and v.get("values"):
                walk(v)

    for f in payload.get("facets") or []:
        walk(f)
    return out


def _country_facet(payload: dict) -> tuple[str | None, list[dict]]:
    """The facet that filters by country: the standard `locationCountry`, or
    a tenant's custom one (Salesforce names its own
    "CF_-_REC_-_LRV_-_..._Country_from_Job_Posting_Location_Extended")."""
    facets = _leaf_facets(payload)
    if facets.get("locationCountry"):
        return "locationCountry", facets["locationCountry"]
    for param, vals in facets.items():
        if re.search(r"country", param, re.I) and any(_US.search(v.get("descriptor", "")) for v in vals):
            return param, vals
    return None, []


def _true_size(payload: dict) -> int:
    """`total`, unless a partitioning facet's counts add up to more: that's
    the tell that `total` is the cap, not the real size."""
    facets = _leaf_facets(payload)
    sums = [sum(v.get("count", 0) for v in facets.get(p, [])) for p in SPLIT_FACETS]
    return max([payload.get("total", 0) or 0, *sums])


class WorkdayConnector(Connector):
    name = "workday"

    def _post(self, client, root: str, facets: dict, offset: int) -> dict:
        r = _request(client, "POST", f"{root}/jobs",
                     json={"appliedFacets": facets, "limit": PAGE_SIZE, "offset": offset, "searchText": ""})
        r.raise_for_status()
        return r.json()

    def _slice(self, client, root: str, facets: dict, first: dict, limit: int | None) -> list[dict]:
        """Page one query to the end. Workday reports `total` only on the
        first page (0 after it), and past CAP serves early pages again
        instead of stopping, so the stop is min(total, CAP), never "an empty
        page"."""
        total = first.get("total", 0) or 0
        stop = min(total, CAP)
        if limit:
            stop = min(stop, limit)
        postings = list(first.get("jobPostings") or [])
        offset = PAGE_SIZE
        while offset < stop:
            postings += self._post(client, root, facets, offset).get("jobPostings") or []
            offset += PAGE_SIZE
        return postings[:stop] if stop else postings

    def _listing(self, client, root: str, base: dict, first: dict, params: list[str]) -> tuple[list[dict], bool]:
        """All postings for `base`, splitting by facet while a query is
        capped. Returns (postings, truncated)."""
        size = _true_size(first)
        if (first.get("total", 0) or 0) < CAP and size < CAP:
            return self._slice(client, root, base, first, None), False
        facets = _leaf_facets(first)
        for i, param in enumerate(params):
            vals = [v for v in facets.get(param, []) if v.get("count")]
            # Only a facet that covers (nearly) every posting partitions it.
            if not vals or sum(v["count"] for v in vals) < 0.9 * size:
                continue
            out, truncated = [], False
            for v in vals:
                sub = {**base, param: [v["id"]]}
                page0 = self._post(client, root, sub, 0)
                got, t = self._listing(client, root, sub, page0, params[i + 1:])
                out += got
                truncated |= t
            return out, truncated
        # Nothing left to split by: take what the cap allows and say so.
        return self._slice(client, root, base, first, None), True

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> Postings:
        tenant, site, host = config["tenant"], config["site"], config.get("host", "wd1")
        root = base_url(tenant, site, host)
        # The public-facing URL differs from the API root (no /wday/cxs segment).
        public_root = f"https://{tenant}.{host}.myworkdayjobs.com/{site}"
        result = Postings()

        with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as client:
            first = self._post(client, root, {}, 0)
            # US only, server side: an H-1B is for US work, and every foreign
            # posting skipped here is a listing slot and a description saved.
            base: dict = {}
            param, countries = _country_facet(first)
            if countries:
                us = [v["id"] for v in countries if _US.search(v.get("descriptor", ""))]
                if not us:
                    result.note = "no US postings"
                    return result
                base = {param: us}
                first = self._post(client, root, base, 0)

            if limit:
                # A freshness check: the first pages, newest first.
                raw, truncated = self._slice(client, root, base, first, limit), False
            else:
                raw, truncated = self._listing(client, root, base, first, SPLIT_FACETS)
            result.truncated = truncated
            if truncated:
                result.note = f"listing capped at {CAP} even after splitting (about {_true_size(first)} postings)"

            seen: set[str] = set()
            for p in raw:
                path = p.get("externalPath")
                if not path or path in seen:
                    continue
                seen.add(path)
                result.append(
                    RawJob(
                        external_id=(p.get("bulletFields") or [path])[0],
                        title=p.get("title", "").strip(),
                        url=f"{public_root}{path}",
                        location=p.get("locationsText"),
                        posted_on=p.get("postedOn"),
                        extra={"path": path},
                    )
                )

            # Descriptions require a second call per posting, so only spend one
            # on postings that survived the title prescreen.
            if prescreen:
                kept = Postings(j for j in result if prescreen(j.title))
                kept.truncated, kept.note = result.truncated, result.note
                result = kept

            if not descriptions:
                return result

            for job in result:
                if known and job.external_id in known:
                    # Already stored with its description: re-crawls only pay
                    # a request for postings they haven't seen.
                    job.extra["known"] = True
                    continue
                if describe and not describe(job.title):
                    # An unclear title: stored listing-only, described later
                    # by the slow background pass or on demand.
                    job.extra["listing_only"] = True
                    continue
                self._describe(client, root, job)

        return result

    def _describe(self, client, root: str, job: RawJob) -> None:
        try:
            d = _request(client, "GET", f"{root}{job.extra['path']}")
            if d.status_code != 200:
                return
            info = d.json().get("jobPostingInfo", {})
        except (httpx.HTTPError, ValueError):
            return
        job.description = html_to_text(info.get("jobDescription"))
        job.location = info.get("location") or job.location
        if info.get("externalUrl"):
            job.url = info["externalUrl"]
        job.remote = "remote" in (job.location or "").lower()

    def fetch_one(self, config: dict, url: str, external_id: str | None = None) -> RawJob | None:
        """One posting's description, by its public URL (lazy fetch)."""
        tenant, site, host = config["tenant"], config["site"], config.get("host", "wd1")
        m = re.search(rf"/{re.escape(site)}(/job/.+)$", url)
        if not m:
            return None
        job = RawJob(external_id="", title="", url=url, extra={"path": m.group(1)})
        with httpx.Client(headers=HEADERS, timeout=30, follow_redirects=True) as client:
            self._describe(client, base_url(tenant, site, host), job)
        return job if job.description else None
