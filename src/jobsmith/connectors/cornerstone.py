"""Cornerstone OnDemand (CSOD) — Arizona, UIC, Wayne State, UGA.

Cornerstone career sites are React SPAs backed by a single public search API,
`POST https://us.api.csod.com/rec-job-search/external/jobs`, which returns full
descriptions and structured locations. The catch is auth: every call carries a
short-lived Bearer JWT that the SPA mints per session and that can't be forged
from outside.

So this connector does the expensive part once — drives a headless browser to
the tenant's career site, lets it mint the token, and captures both the token
and the exact request body (which carries the tenant's careerSiteId / cultureId)
off the wire — then replays that body page by page over plain HTTP. One browser
load, then fast JSON pagination.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx

from .base import Connector, RawJob, html_to_text

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
SEARCH_API = "https://us.api.csod.com/rec-job-search/external/jobs"
PAGE = 100
MAX_PAGES = 60


def _capture(url: str) -> tuple[str, dict] | None:
    """Load a career-site URL in a browser and capture (bearer token, request
    body template) from the first job-search call it makes. Returns None if the
    page fired no search (e.g. it was a login redirect, wrong careerSiteId)."""
    from playwright.sync_api import sync_playwright

    captured: dict = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page(user_agent=UA)

        def on_req(r):
            if SEARCH_API in r.url and r.method == "POST" and "token" not in captured:
                try:
                    captured["token"] = r.headers.get("authorization")
                    captured["body"] = json.loads(r.post_data or "{}")
                except Exception:
                    pass

        page.on("request", on_req)
        try:
            page.goto(url, wait_until="networkidle", timeout=40000)
            page.wait_for_timeout(3500)
        except Exception:
            pass
        finally:
            browser.close()
    if captured.get("token") and captured.get("body"):
        return captured["token"], captured["body"]
    return None


def _site_url(tenant: str, site_id: int) -> str:
    return f"https://{tenant}.csod.com/ux/ats/careersite/{site_id}/home?c={tenant}"


def _headers(token: str) -> dict:
    return {
        "authorization": token,
        "csod-accept-language": "en-US",
        "content-type": "application/json",
        "User-Agent": UA,
    }


def _page(client: httpx.Client, token: str, template: dict, page: int) -> tuple[list, int]:
    """One page of results: (requisitions, totalCount)."""
    body = {**template, "pageNumber": page, "pageSize": PAGE, "searchText": ""}
    r = client.post(SEARCH_API, headers=_headers(token), json=body)
    r.raise_for_status()
    data = r.json().get("data", {})
    return data.get("requisitions", []), int(data.get("totalCount") or 0)


class CornerstoneConnector(Connector):
    name = "cornerstone"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        tenant = config.get("tenant")
        if not tenant:
            dom = (employer.get("domain") or "").lower().replace("www.", "")
            tenant = dom.split(".")[0] if dom else None
        if not tenant:
            return None
        if config.get("site_id") is not None:
            return {"tenant": tenant, "site_id": config["site_id"]}
        # The tenant's root just redirects to login; the search only fires on the
        # careersite home, whose numeric id varies. Probe the small range it
        # lives in and keep the site with the most postings — a tenant can have
        # several careersites (an empty default at id 1, the real board at id 4).
        best_id, best_n = None, 0
        for sid in range(1, 13):
            cap = _capture(_site_url(tenant, sid))
            if not cap:
                continue
            token, template = cap
            try:
                with httpx.Client(timeout=30) as client:
                    _, total = _page(client, token, template, 1)
            except (httpx.HTTPError, ValueError):
                continue
            if total > best_n:
                best_id, best_n = sid, total
            if best_n >= 25:  # clearly the primary board; stop probing
                break
        return {"tenant": tenant, "site_id": best_id} if best_id is not None else None

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        tenant = config.get("tenant")
        site_id = config.get("site_id")
        if not tenant or site_id is None:
            return []
        minted = _capture(_site_url(tenant, site_id))
        if not minted:
            return []
        token, template = minted
        site_id = template.get("careerSiteId", site_id)

        jobs: list[RawJob] = []
        with httpx.Client(timeout=30) as client:
            total = None
            for page in range(1, MAX_PAGES + 1):
                try:
                    reqs, page_total = _page(client, token, template, page)
                except (httpx.HTTPError, ValueError):
                    break
                if total is None:
                    total = page_total
                if not reqs:
                    break
                for j in reqs:
                    rid = str(j.get("requisitionId"))
                    locs = j.get("locations") or []
                    loc = None
                    if locs:
                        loc = ", ".join(x for x in (locs[0].get("city"), locs[0].get("state")) if x)
                    title = (j.get("displayJobTitle") or "").strip()
                    if prescreen and not prescreen(title):
                        continue
                    jobs.append(
                        RawJob(
                            external_id=rid,
                            title=title,
                            url=f"https://{tenant}.csod.com/ux/ats/careersite/{site_id}/job/{rid}?c={tenant}",
                            location=loc or None,
                            description=html_to_text(j.get("externalDescription")) if descriptions else None,
                            posted_on=j.get("postingEffectiveDate"),
                            remote=any((x.get("city") or "").lower() == "remote" for x in locs),
                        )
                    )
                    if limit and len(jobs) >= limit:
                        return jobs
                if len(jobs) >= (total or 0):
                    break
        return jobs
