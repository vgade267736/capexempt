"""Oracle Taleo career sections (`{tenant}.taleo.net/careersection/{section}`).

Many Taleo customers have moved on (UnitedHealth and MD Anderson to their own
sites, Iowa and Zions to SelectMinds), so `resolve` follows the tenant's
default career-section URL and accepts it only if it still lands on a Taleo
career section. Of 15 detected tenants checked in Dec 2026, 10 did.

The listing is the JSON the job-search page itself posts to:
`/careersection/rest/jobboard/searchjobs?portal={id}`, 25 postings a page,
with `pagingData.totalCount`. Which column holds what varies by tenant, so
the title and location come from the response's own `linkedColumn` and
`locationsColumns` indexes, and the date from whichever column looks like one.

Descriptions come from the job-detail page, where Taleo keeps them URL-encoded
inside a hidden `initialHistory` field, separated by `!|!`. Taleo also serves
a malformed gzip body to some clients, so requests ask for `identity`.

Only the tenant's default career section is crawled; a tenant with separate
faculty and staff sections (Pitt) shows the default one.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Callable
from urllib.parse import unquote

import httpx

from .base import Connector, Postings, RawJob, html_to_text
from .jsonld import HEADERS, _Site
from .workday import GENERIC

MAX_PAGES = 200  # 25 per page: 5,000 postings, far above any tenant seen
_DATE = re.compile(r"^([A-Z][a-z]{2} \d{1,2}, \d{4}|\d{2}/\d{2}/\d{2})$")
# The portal id most tenants' pages carry (Dec 2026). Georgia State's page leaves
# its portal field empty, and this one serves its listing.
DEFAULT_PORTAL = "101430233"
_SECTION = re.compile(r"https://([\w-]+)\.taleo\.net/careersection/([\w.-]+)/jobsearch\.ftl")


def _headers() -> dict:
    return {**HEADERS, "Accept-Encoding": "identity"}


def _body(page: int) -> dict:
    return {
        "multilineEnabled": False,
        "sortingSelection": {"sortBySelectionParam": "3", "ascendingSortingOrder": "false"},
        "fieldData": {"fields": {"KEYWORD": "", "LOCATION": "", "ORGANIZATION": ""}, "valid": True},
        "filterSelectionParam": {"searchFilterSelections": []},
        "advancedSearchFiltersSelectionParam": {"searchFilterSelections": []},
        "pageNo": page,
    }


def _iso(v: str | None) -> str | None:
    for fmt in ("%b %d, %Y", "%m/%d/%y"):
        try:
            return dt.datetime.strptime(v, fmt).date().isoformat() if v else None
        except ValueError:
            continue
    return v


def _location(raw: str) -> str | None:
    # '["US-West Virginia-Morgantown"]' -> "Morgantown, West Virginia, US"
    try:
        locs = json.loads(raw) if raw.startswith("[") else [raw]
    except ValueError:
        locs = [raw]
    out = []
    for loc in locs:
        parts = [p.strip() for p in str(loc).split("-") if p.strip()]
        out.append(", ".join(reversed(parts)) if 1 < len(parts) <= 4 else str(loc))
    return " / ".join(dict.fromkeys(out))[:300] or None


def description(html: str) -> str | None:
    m = re.search(r'name="initialHistory"[^>]*value="([^"]*)"', html)
    if not m:
        return None
    # The description fields are the URL-encoded HTML ones; the rest are ids,
    # flags and the "Submission for the position" caption.
    parts = []
    for field in m.group(1).split("!|!"):
        field = field.removeprefix("!*!")
        if "%3C" in field and len(field) > 200:
            text = html_to_text(unquote(field.replace("%5C:", ":")))
            if text and text not in parts:
                parts.append(text)
    return "\n\n".join(parts) or None


class TaleoConnector(Connector):
    name = "taleo"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        from .workday import identity_tokens

        tenant = config.get("tenant")
        if not tenant:
            return None
        with httpx.Client(headers=_headers(), follow_redirects=True) as client:
            site = _Site(client, f"https://{tenant}.taleo.net")
            start = f"https://{tenant}.taleo.net/careersection/{config['section']}/jobsearch.ftl" \
                if config.get("section") else f"https://{tenant}.taleo.net/careersection/jobsearch.ftl"
            r = site.get(start)
            if not r or r.status_code != 200:
                return None
            m = _SECTION.match(str(r.url))
            if not m:
                return None  # redirected off Taleo: the tenant has moved on
            # Identity: the career section names its employer somewhere on the
            # page, by a distinctive word or by its first word ("HDR").
            page = r.text.lower()
            name = employer.get("name") or ""
            tokens = identity_tokens(name)
            first = (re.findall(r"[a-z0-9]+", name.lower()) or [""])[0]
            named = (len(first) >= 3 and first not in GENERIC and re.search(rf"\b{re.escape(first)}\b", page))
            if tokens and not named and not any(t in page for t in tokens):
                return None
            found = re.search(r"portal[=:\"\s]+(\d{6,})", r.text)
            cfg = {"tenant": m.group(1), "section": m.group(2), "portal": found.group(1) if found else DEFAULT_PORTAL}
            # A section can report a count and still list nothing for this
            # portal (Schneider Electric); only a non-empty list proves it.
            data = self._search(site, cfg, 1)
            return cfg if data and data.get("requisitionList") else None

    def _search(self, site: _Site, config: dict, page: int) -> dict | None:
        url = (f"https://{config['tenant']}.taleo.net/careersection/rest/jobboard/searchjobs"
               f"?lang=en&portal={config['portal']}")
        r = site.post(url, json=_body(page), headers={"Content-Type": "application/json", "Accept": "application/json", "tz": "GMT-05:00"})
        if not r or r.status_code != 200:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def _detail_url(self, config: dict, contest: str) -> str:
        return (f"https://{config['tenant']}.taleo.net/careersection/{config['section']}"
                f"/jobdetail.ftl?job={contest}&lang=en")

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> Postings:
        result = Postings()
        with httpx.Client(headers=_headers(), follow_redirects=True) as client:
            site = _Site(client, f"https://{config['tenant']}.taleo.net")
            page, total = 1, None
            while page <= MAX_PAGES:
                data = self._search(site, config, page)
                if data is None:
                    result.truncated, result.note = True, f"search page {page} failed"
                    break
                paging = data.get("pagingData") or {}
                total = paging.get("totalCount") or 0
                reqs = data.get("requisitionList") or []
                for req in reqs:
                    cols = req.get("column") or []
                    contest = str(req.get("contestNo") or req.get("jobId") or "")
                    ti = req.get("linkedColumn") or 0
                    title = (cols[ti] if len(cols) > ti else "").strip()
                    if not contest or not title or (prescreen and not prescreen(title)):
                        continue
                    li = (req.get("locationsColumns") or [None])[0]
                    job = RawJob(
                        external_id=contest, title=title, url=self._detail_url(config, contest),
                        location=_location(cols[li]) if li is not None and len(cols) > li else None,
                        posted_on=_iso(next((c for c in cols if isinstance(c, str) and _DATE.match(c)), None)),
                    )
                    if known and contest in known:
                        job.extra["known"] = True
                    elif describe and not describe(title):
                        job.extra["listing_only"] = True
                    elif descriptions:
                        r = site.get(job.url)
                        job.description = description(r.text) if r and r.status_code == 200 else None
                    result.append(job)
                    if limit and len(result) >= limit:
                        result.truncated = True
                        return result
                if not reqs or page * (paging.get("pageSize") or 25) >= total:
                    break
                page += 1
            else:
                result.truncated, result.note = True, f"stopped at {MAX_PAGES} pages"
        return result

    def fetch_one(self, config: dict, url: str, external_id: str | None = None) -> RawJob | None:
        with httpx.Client(headers=_headers(), follow_redirects=True) as client:
            r = _Site(client, f"https://{config['tenant']}.taleo.net").get(url)
        if not r or r.status_code != 200:
            return None
        desc = description(r.text)
        title = re.search(r"<title>([^<]*)</title>", r.text)
        return RawJob(external_id=external_id or url, title=(title.group(1).strip() if title else ""),
                      url=url, description=desc) if desc else None
