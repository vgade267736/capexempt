"""Greenhouse and Lever — both publish documented public job-board APIs, so
these connectors are trivial. Used by the research nonprofits (AI2, Flatiron,
Allen Institute) rather than the universities."""

from __future__ import annotations

import httpx

from collections.abc import Callable

from .base import Connector, RawJob, html_to_text

UA = {"User-Agent": "capexempt/0.1", "Accept": "application/json"}


class GreenhouseConnector(Connector):
    name = "greenhouse"

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        board = config["board"]
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        with httpx.Client(headers=UA, timeout=30) as client:
            r = client.get(url)
            r.raise_for_status()
            data = r.json().get("jobs", [])

        jobs = []
        for j in data[: limit or len(data)]:
            loc = (j.get("location") or {}).get("name")
            jobs.append(
                RawJob(
                    external_id=str(j["id"]),
                    title=j.get("title", "").strip(),
                    url=j.get("absolute_url", ""),
                    location=loc,
                    # Greenhouse HTML-escapes the content field.
                    description=html_to_text(j.get("content", "").replace("&lt;", "<").replace("&gt;", ">")),
                    posted_on=j.get("updated_at"),
                    remote="remote" in (loc or "").lower(),
                )
            )
        if prescreen:
            jobs = [j for j in jobs if prescreen(j.title)]
        return jobs


class LeverConnector(Connector):
    name = "lever"

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        company = config["company"]
        url = f"https://api.lever.co/v0/postings/{company}?mode=json"
        with httpx.Client(headers=UA, timeout=30) as client:
            r = client.get(url)
            r.raise_for_status()
            data = r.json()

        jobs = []
        for j in data[: limit or len(data)]:
            loc = (j.get("categories") or {}).get("location")
            jobs.append(
                RawJob(
                    external_id=j["id"],
                    title=j.get("text", "").strip(),
                    url=j.get("hostedUrl", ""),
                    location=loc,
                    description=html_to_text(j.get("descriptionPlain") or j.get("description")),
                    posted_on=str(j.get("createdAt", "")),
                    remote="remote" in (loc or "").lower(),
                )
            )
        if prescreen:
            jobs = [j for j in jobs if prescreen(j.title)]
        return jobs
