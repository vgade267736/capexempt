"""Ashby — the job board of choice for a large share of venture-backed
companies, so it matters once the registry reaches beyond universities.

The public posting API (api.ashbyhq.com/posting-api/job-board/{org}) returns
every listed job with its description inline in one call, so there's no
pagination and no per-job fetch. An unknown org is a plain 404.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from .base import Connector, RawJob

UA = {"User-Agent": "capexempt/0.1", "Accept": "application/json"}
API = "https://api.ashbyhq.com/posting-api/job-board/{org}"


class AshbyConnector(Connector):
    name = "ashby"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        # Rows detected before this connector existed stored the slug as `tenant`.
        org = config.get("org") or config.get("tenant")
        if not org:
            return None
        config = {"org": org}
        try:
            r = httpx.get(API.format(org=org), headers=UA, timeout=20)
        except httpx.HTTPError:
            return None
        return config if r.status_code == 200 else None

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        org = config.get("org") or config["tenant"]
        with httpx.Client(headers=UA, timeout=30) as client:
            r = client.get(API.format(org=org), params={"includeCompensation": "true"})
            r.raise_for_status()
            data = r.json().get("jobs") or []

        jobs = []
        for j in data:
            if not j.get("isListed", True):
                continue
            title = (j.get("title") or "").strip()
            if prescreen and not prescreen(title):
                continue
            locs = [j.get("location")] + [x.get("location") for x in j.get("secondaryLocations") or []]
            # jobs.location is String(300); a posting open in dozens of cities
            # would overflow it and fail the whole employer's upsert.
            location = " / ".join(dict.fromkeys(l for l in locs if l))[:300]
            comp = (j.get("compensation") or {}).get("scrapeableCompensationSalarySummary")
            desc = j.get("descriptionPlain") if descriptions else None
            if desc and comp:
                desc = f"Compensation: {comp}\n\n{desc}"
            jobs.append(
                RawJob(
                    external_id=j["id"],
                    title=title,
                    url=j.get("jobUrl") or "",
                    location=location or None,
                    description=desc,
                    posted_on=j.get("publishedAt"),
                    remote=bool(j.get("isRemote")) or "remote" in location.lower(),
                    extra={"apply_url": j.get("applyUrl"), "compensation": comp},
                )
            )
            if limit and len(jobs) >= limit:
                break
        return jobs
