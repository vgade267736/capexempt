"""Amazon (amazon.jobs), through the JSON its own search page calls.

`/en/search.json` returns 100 postings a page with the full description and
both qualification lists inline, so a crawl is the listing alone: no per-posting
fetch, and `known`/`describe` cost nothing to honour.

Two quirks:

- The search stops at 10,000 results (offset 10000 returns no jobs) while
  the US has ~12,500 open postings. The `normalized_state_name` facet splits
  the country into slices that each fit (the largest, Washington, is ~5,300).
- Postings name the legal entity that hires (Amazon.com Services LLC, Amazon
  Web Services, Inc., Amazon Data Services, ...), each a separate LCA filer
  here. The search has no entity filter, so reading the listing once per
  entity would cost five full crawls; postings land on the employer this
  connector is configured for, with the posting's own entity in
  `extra["company"]`.

robots.txt (Dec 2026) disallows only `/internal` paths for `*`.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Callable

import httpx

from .base import Connector, Postings, RawJob, html_to_text
from .jsonld import HEADERS, _Site

BASE = "https://www.amazon.jobs"
SEARCH = f"{BASE}/en/search.json"
PAGE = 100
CAP = 10_000


def _posted(v: str | None) -> str | None:
    # "December  6, 2026" (double space before single-digit days)
    s = re.sub(r"\s+", " ", v or "").strip()
    try:
        return dt.datetime.strptime(s, "%B %d, %Y").date().isoformat()
    except ValueError:
        return s or None


def _description(j: dict) -> str:
    parts = [html_to_text(j.get("description")) or ""]
    for key, label in (("basic_qualifications", "Basic qualifications"),
                       ("preferred_qualifications", "Preferred qualifications")):
        text = html_to_text(j.get(key))
        if text:
            parts.append(f"{label}:\n{text}")
    return "\n\n".join(p for p in parts if p).strip()


class AmazonConnector(Connector):
    name = "amazon"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        # Identity is the domain: amazon.jobs is only ever Amazon's board.
        if (employer.get("domain") or "").lower().removeprefix("www.") != "amazon.com":
            return None
        return {"country": config.get("country") or "USA"}

    def _get(self, site: _Site, params: dict) -> dict | None:
        r = site.get(str(httpx.URL(SEARCH, params=params)))
        if not r or r.status_code != 200:
            return None
        try:
            return r.json()
        except ValueError:
            return None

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
        base = {"country": config.get("country") or "USA", "sort": "recent"}
        with httpx.Client(headers={**HEADERS, "Accept": "application/json"}, follow_redirects=True) as client:
            site = _Site(client, BASE)
            first = self._get(site, {**base, "offset": 0, "result_limit": 1, "facets[]": "normalized_state_name"})
            if not first:
                result.truncated, result.note = True, "search did not answer"
                return result
            slices: list[dict] = [{}]
            if first.get("hits", 0) >= CAP:
                states = (first.get("facets") or {}).get("normalized_state_name_facet") or []
                slices = [{"normalized_state_name[]": k} for f in states for k in f]
                if any(n >= CAP for f in states for n in f.values()):
                    result.truncated, result.note = True, "a state slice is over the 10,000 cap"

            seen: set[str] = set()
            for extra in slices:
                offset, total = 0, None
                while offset < min(total if total is not None else CAP, CAP):
                    data = self._get(site, {**base, **extra, "offset": offset, "result_limit": PAGE})
                    if data is None:
                        # A missing page leaves the listing incomplete.
                        result.truncated, result.note = True, f"page at offset {offset} failed"
                        break
                    total = data.get("hits") or 0
                    jobs = data.get("jobs") or []
                    if not jobs:
                        break
                    for j in jobs:
                        jid = str(j.get("id_icims") or j.get("id") or "")
                        # Multi-state postings appear in each state's slice.
                        if not jid or jid in seen:
                            continue
                        seen.add(jid)
                        title = (j.get("title") or "").strip()
                        if prescreen and not prescreen(title):
                            continue
                        job = RawJob(
                            external_id=jid, title=title, url=BASE + (j.get("job_path") or f"/en/jobs/{jid}"),
                            location=j.get("normalized_location") or j.get("location"),
                            posted_on=_posted(j.get("posted_date")),
                            extra={"company": j.get("company_name"), "category": j.get("job_category")},
                        )
                        # The description comes with the listing, so it is
                        # stored whatever `known`/`describe` say.
                        if descriptions:
                            job.description = _description(j)
                        if known and jid in known:
                            job.extra["known"] = True
                        result.append(job)
                        if limit and len(result) >= limit:
                            result.truncated = True
                            return result
                    offset += PAGE
        return result

    def fetch_one(self, config: dict, url: str, external_id: str | None = None) -> RawJob | None:
        """One posting by id, through the same search (it matches job ids)."""
        jid = external_id or (re.search(r"/jobs/(\d+)", url) or [None, None])[1]
        if not jid:
            return None
        with httpx.Client(headers={**HEADERS, "Accept": "application/json"}, follow_redirects=True) as client:
            data = self._get(_Site(client, BASE), {"base_query": jid, "result_limit": 10})
        for j in (data or {}).get("jobs") or []:
            if str(j.get("id_icims")) == str(jid):
                return RawJob(external_id=str(jid), title=j.get("title") or "", url=url,
                              location=j.get("normalized_location"), posted_on=_posted(j.get("posted_date")),
                              description=_description(j), extra={"company": j.get("company_name")})
        return None
