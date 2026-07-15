"""SmartRecruiters — Harvard and others. Documented public postings API:

    GET https://api.smartrecruiters.com/v1/companies/{company}/postings

The list endpoint paginates and carries location and a stable posting id; a
second call per posting fills in the full job-ad text.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import httpx

from .base import Connector, RawJob, html_to_text

UA = {"User-Agent": "capexempt/0.1", "Accept": "application/json"}
PAGE = 100


class SmartRecruitersConnector(Connector):
    name = "smartrecruiters"

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
    ) -> list[RawJob]:
        company = config["company"]
        base = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
        jobs: list[RawJob] = []

        with httpx.Client(headers=UA, timeout=30) as client:
            offset = 0
            while True:
                r = client.get(base, params={"limit": PAGE, "offset": offset})
                r.raise_for_status()
                payload = r.json()
                content = payload.get("content", [])
                if not content:
                    break

                for p in content:
                    loc = p.get("location", {})
                    city = ", ".join(
                        x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x
                    )
                    jobs.append(
                        RawJob(
                            external_id=p["id"],
                            title=p.get("name", "").strip(),
                            url=p.get("applyUrl")
                            or f"https://jobs.smartrecruiters.com/{company}/{p['id']}",
                            location=city or None,
                            posted_on=p.get("releasedDate"),
                            remote=bool(loc.get("remote")),
                        )
                    )
                offset += PAGE
                if (limit and len(jobs) >= limit) or offset >= payload.get("totalFound", 0):
                    break
                time.sleep(0.2)

        if prescreen:
            jobs = [j for j in jobs if prescreen(j.title)]

        if not descriptions:
            return jobs

        # Full ad text is a per-posting call; only spend it on survivors.
        with httpx.Client(headers=UA, timeout=30) as client:
            for job in jobs[: limit or len(jobs)]:
                try:
                    d = client.get(f"{base}/{job.external_id}")
                    if d.status_code != 200:
                        continue
                    sections = d.json().get("jobAd", {}).get("sections", {})
                    parts = [
                        sections.get(k, {}).get("text", "")
                        for k in ("jobDescription", "qualifications", "additionalInformation")
                    ]
                    job.description = html_to_text("\n".join(p for p in parts if p))
                except (httpx.HTTPError, ValueError):
                    continue
                time.sleep(0.15)

        return jobs
