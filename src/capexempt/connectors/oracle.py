"""Oracle Recruiting Cloud (ORC) — Taleo's modern successor, run by Stanford,
UCSF, Rice, USF and a lot of the big med centers.

Unlike Taleo, ORC exposes a clean public REST API on the Fusion Apps host:

    GET https://{fahost}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
        ?finder=findReqs;siteNumber={site},limit=...,offset=...

The catch is *finding* the host and site. Employers front ORC behind their own
domain (careers.ucsf.edu, careersearch.stanford.edu), and the real
`*.fa.*.oraclecloud.com` host + `CX_n` site number are only visible once you
load that careers page — so `resolve` scrapes them out of it, then everything
after is plain JSON.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import httpx

from .base import Connector, RawJob, html_to_text

UA = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Encoding": "identity",
    "REST-Framework-Version": "3",
}
PAGE = 50
_FA_HOST = re.compile(r"([a-z0-9\-]+\.fa\.[a-z0-9]+\.oraclecloud\.com)")
_SITE = re.compile(r"(CX_\d+)")


def _api(fahost: str) -> str:
    return f"https://{fahost}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"


class OracleConnector(Connector):
    name = "oracle"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        """Discover the Fusion host + site from the employer's careers page.

        ORC is embedded behind the university domain, so we try the usual
        careers subdomains, read the first `*.fa.*.oraclecloud.com` host and
        `CX_n` site out of the HTML, and confirm the REST endpoint actually
        returns jobs before trusting it.
        """
        if config.get("fahost") and config.get("site"):
            return config

        domain = (employer.get("domain") or "").lower().replace("www.", "")
        if not domain:
            return None
        candidates = [
            f"https://careers.{domain}",
            f"https://careersearch.{domain}",
            f"https://jobs.{domain}",
            f"https://employment.{domain}",
            f"https://{domain}/careers",
        ]
        with httpx.Client(headers=UA, timeout=25, follow_redirects=True) as client:
            for url in candidates:
                try:
                    r = client.get(url)
                except httpx.HTTPError:
                    continue
                if r.status_code != 200:
                    continue
                hosts = _FA_HOST.findall(r.text)
                sites = _SITE.findall(r.text)
                if not hosts or not sites:
                    continue
                for fahost in dict.fromkeys(hosts):
                    for site in dict.fromkeys(sites):
                        if self._count(fahost, site, client) > 0:
                            return {"fahost": fahost, "site": site, "careers_url": url}
        return None

    def _count(self, fahost: str, site: str, client: httpx.Client) -> int:
        try:
            r = client.get(
                _api(fahost),
                params={
                    "onlyData": "true",
                    "finder": f"findReqs;siteNumber={site},limit=1",
                },
            )
            if r.status_code != 200:
                return 0
            return int(r.json()["items"][0].get("TotalJobsCount") or 0)
        except (httpx.HTTPError, ValueError, KeyError, IndexError):
            return 0

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        fahost, site = config.get("fahost"), config.get("site")
        if not fahost or not site:
            return []

        jobs: list[RawJob] = []
        with httpx.Client(headers=UA, timeout=30, follow_redirects=True) as client:
            offset = 0
            total = None
            while True:
                finder = (
                    f"findReqs;siteNumber={site},limit={PAGE},offset={offset},"
                    "sortBy=POSTING_DATES_DESC"
                )
                r = client.get(
                    _api(fahost),
                    params={
                        "onlyData": "true",
                        "expand": "requisitionList.secondaryLocations",
                        "finder": finder,
                    },
                )
                r.raise_for_status()
                block = r.json()["items"][0]
                if total is None:
                    total = int(block.get("TotalJobsCount") or 0)
                items = block.get("requisitionList", {}).get("items", [])
                if not items:
                    break

                for j in items:
                    rid = str(j.get("Id") or "")
                    if not rid:
                        continue
                    loc = j.get("PrimaryLocation")
                    secs = j.get("secondaryLocations") or []
                    if not loc and secs:
                        loc = secs[0].get("Name")
                    jobs.append(
                        RawJob(
                            external_id=rid,
                            title=(j.get("Title") or "").strip(),
                            url=f"https://{fahost}/hcmUI/CandidateExperience/en/sites/{site}/job/{rid}",
                            location=loc,
                            posted_on=j.get("PostedDate"),
                            remote=(j.get("WorkplaceTypeCode") or "").endswith("REMOTE"),
                        )
                    )

                offset += PAGE
                if (limit and len(jobs) >= limit) or offset >= (total or 0):
                    break

        if prescreen:
            jobs = [j for j in jobs if prescreen(j.title)]
        if not descriptions:
            return jobs

        # Full ad text is a per-posting detail call; only spend it on survivors.
        with httpx.Client(headers=UA, timeout=30, follow_redirects=True) as client:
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
                    d = client.get(
                        f"https://{fahost}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails",
                        params={
                            "onlyData": "true",
                            "expand": "all",
                            "finder": f'ById;Id="{job.external_id}",siteNumber={site}',
                        },
                    )
                    if d.status_code != 200:
                        continue
                    di = d.json()["items"][0]
                    parts = [
                        di.get("ExternalDescriptionStr"),
                        di.get("ExternalResponsibilitiesStr"),
                        di.get("ExternalQualificationsStr"),
                    ]
                    job.description = html_to_text("\n".join(p for p in parts if p))
                except (httpx.HTTPError, ValueError, KeyError, IndexError):
                    continue

        return jobs
