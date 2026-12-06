"""Employer registry: merge sources, then resolve each employer's ATS endpoint.

Two sources, deliberately layered:
  - DOL LCA disclosure data (`jobsmith import-lca`): every H-1B sponsor's filing
    counts, wages and NAICS code. Breadth + proof they actually sponsor.
  - data/employers.yaml (`jobsmith seed`): a hand-curated overlay carrying the
    things that data has no idea about — verified ATS endpoints and the
    citizenship_risk flag for clearance-gated labs.

The overlay attaches to an existing imported row when it can match one (by name),
so we don't end up with "Carnegie Mellon University" twice.
"""

from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import httpx
import yaml

from .connectors.workday import HOSTS, find_host, find_site, probe, validate
from .db import Employer, session

SEED = Path(__file__).resolve().parents[2] / "data" / "employers.yaml"


def norm(name: str) -> str:
    """Normalize an employer name for cross-source matching."""
    n = name.lower()
    n = re.sub(r"\b(the|inc|llc|corporation|corp)\b", "", n)
    n = re.sub(r"[^a-z0-9]+", "", n)
    return n


def load_seed(path: Path = SEED) -> tuple[int, int]:
    """Apply the curated overlay. Returns (attached_to_existing, created_new)."""
    data = yaml.safe_load(path.read_text())["employers"]
    attached = created = 0

    with session() as s:
        by_name = {norm(e.name): e for e in s.query(Employer).all()}
        by_slug = {e.slug: e for e in s.query(Employer).all()}

        for e in data:
            emp = by_slug.get(e["slug"]) or by_name.get(norm(e["name"]))
            if emp is None:
                emp = Employer(slug=e["slug"], source="seed")
                s.add(emp)
                emp.name = e["name"]
                emp.state = e.get("state")
                emp.exempt_category = e["category"]
                emp.exempt_confidence = e.get("confidence", 0.5)
                emp.exempt_evidence = [f"curated seed: {e['category']}"]
                created += 1
            else:
                # The import already knows this employer. Keep its LCA data and
                # classification; only add what the overlay uniquely provides.
                attached += 1

            emp.citizenship_risk = e.get("citizenship_risk", False)
            if e.get("notes"):
                emp.notes = e["notes"]
            # The fingerprinter keys off domain; without it a seed-only employer
            # can never be detected, only guessed at.
            if e.get("domain") and not emp.domain:
                emp.domain = e["domain"]

            ats = e.get("ats") or {}
            # Never clobber an endpoint we've already verified against the live API.
            if ats and not emp.ats_verified_at:
                emp.ats = ats.get("type")
                emp.ats_config = {k: v for k, v in ats.items() if k != "type"}
        s.commit()

    return attached, created


def tenant_guesses(emp: Employer) -> list[str]:
    """Candidate Workday tenant names for an employer.

    Only sources we can trust to be *about this employer*: curated candidates
    and the employer's own web domain (umich.edu -> "umich", which is in fact
    the tenant).

    Deliberately no acronyms. An earlier version derived "ms" from "Michigan
    State University" — and `ms` is a live Workday tenant belonging to a wealth
    management firm, so Michigan State, Mississippi State and Montana State all
    resolved to the same stranger's job board. A short guessed tenant will
    eventually collide with someone; the domain won't.
    """
    cfg = emp.ats_config or {}
    out: list[str] = [c["tenant"] for c in cfg.get("candidates", [])]
    if cfg.get("tenant"):  # observed by the ATS fingerprinter — trust it first
        out.insert(0, cfg["tenant"])

    if emp.domain:
        parts = emp.domain.lower().replace("www.", "").split(".")
        out.append(parts[0])
        if len(parts) > 2:  # medicine.yale.edu -> also try "yale"
            out.append(parts[-2])

    # Curated seed slugs are short handles ("cmu"); imported slugs are long
    # sentences ("carnegie-mellon-university") and are useless as tenants.
    if "-" not in emp.slug:
        out.append(emp.slug)

    return list(dict.fromkeys(t for t in out if t and len(t) >= 3))


def _resolve(tenants: list[str], name: str, client: httpx.Client) -> tuple[dict, int] | None:
    """Find a live tenant/site/host among candidate tenant names.

    Two-stage, exploiting that the Workday API distinguishes its failures:
    404 means the tenant exists on this host but the site slug is wrong, 422
    means the tenant isn't here at all. So we locate the host with one cheap
    probe per shard, then brute-force site slugs against a tenant we already
    know is live — instead of searching the full host x site grid.

    Every hit is then identity-checked against `name`, because a live endpoint
    is not the same thing as *this employer's* endpoint.
    """
    for tenant in tenants:
        host = find_host(tenant, client)
        if host is None:
            continue
        found = find_site(tenant, host, client)
        if found is None:
            continue  # real tenant, but its site slug isn't one we guess
        site, total = found
        if not validate(tenant, site, host, name, client):
            continue  # live board, wrong company
        return ({"tenant": tenant, "site": site, "host": host}, total)
    return None


def _resolve_one(task: dict) -> dict:
    """Network-only half of discovery, safe to run on a worker thread."""
    with httpx.Client(follow_redirects=True) as client:
        cfg = task["ats_config"] or {}
        # Re-check an endpoint we already have. A config from the fingerprinter
        # has no host, and still has to pass the same identity check as a guess —
        # detection can latch onto a stray link (Triad -> tenant "chess").
        if cfg.get("tenant") and cfg.get("site"):
            for host in ([cfg["host"]] if cfg.get("host") else HOSTS):
                total = probe(cfg["tenant"], cfg["site"], host, client)
                if total is None:
                    continue
                if not validate(cfg["tenant"], cfg["site"], host, task["name"], client):
                    break  # live board, wrong employer
                return {**task, "config": {**cfg, "host": host}, "total": total}

        hit = _resolve(task["tenants"], task["name"], client)
        if hit:
            config, total = hit
            return {**task, "config": config, "total": total}
    return {**task, "config": None, "total": None}


def verify_connectors(only: str | None = None) -> list[tuple[str, str, int | str]]:
    """Verify non-Workday employers by actually calling their connector.

    `discover` only ever marks Workday endpoints verified, so employers on any
    other platform — including the Greenhouse boards in the seed file — were
    silently never crawled. Anything we have a connector for gets checked here:
    if a real fetch returns postings, it's live.
    """
    from . import connectors

    results: list[tuple[str, str, int | str]] = []
    with session() as s:
        # No `ats_config != {}` filter: Oracle employers arrive with an empty
        # config and only get a concrete endpoint from resolve() below.
        q = s.query(Employer).filter(Employer.ats.isnot(None), Employer.ats != "workday")
        if only:
            q = q.filter(Employer.slug == only)

        for emp in q.all():
            conn = connectors.get(emp.ats)
            if conn is None:
                continue  # platform detected, but no connector written yet

            # Discover/complete the endpoint (host, site number) if the connector
            # needs it, and persist so the crawl reuses it instead of re-probing.
            try:
                resolved = conn.resolve(
                    dict(emp.ats_config or {}),
                    {"domain": emp.domain, "name": emp.name, "slug": emp.slug},
                )
            except Exception as exc:
                emp.ats_verified_at = None
                results.append((emp.slug, emp.ats, f"resolve error: {str(exc)[:32]}"))
                continue
            if resolved is None:
                emp.ats_verified_at = None
                results.append((emp.slug, emp.ats, "unresolved"))
                continue
            emp.ats_config = resolved

            try:
                jobs = conn.fetch(emp.ats_config, limit=1)
            except Exception as exc:
                emp.ats_verified_at = None
                results.append((emp.slug, emp.ats, f"error: {str(exc)[:40]}"))
                continue
            if jobs:
                emp.ats_verified_at = dt.datetime.now(dt.timezone.utc)
                results.append((emp.slug, emp.ats, len(jobs)))
            else:
                emp.ats_verified_at = None
                results.append((emp.slug, emp.ats, "no postings"))
        s.commit()
    return results


def discover(
    only: str | None = None, top: int | None = None, workers: int = 12, category: str | None = None,
    detected: bool = False,
) -> list[tuple[str, str, int]]:
    """Resolve and persist a live Workday endpoint per employer.

    `top` spends the discovery budget on the N employers with the most LCA
    filings. Probing all ~2,350 is tens of thousands of requests, and an
    employer who has never filed an LCA isn't worth crawling anyway.

    Resolution is network-bound and embarrassingly parallel, so it runs on a
    thread pool; DB writes stay on the main thread.
    """
    with session() as s:
        q = s.query(Employer)
        if only:
            q = q.filter(Employer.slug == only)
        else:
            if detected:
                # Just the fingerprinted tenants still waiting on a check:
                # cheap (one probe each) and the highest-yield discovery there is.
                q = q.filter(Employer.ats == "workday", Employer.ats_verified_at.is_(None),
                             Employer.detected_at.isnot(None))
            else:
                # Skip employers already known to use some other ATS.
                q = q.filter((Employer.ats == "workday") | (Employer.ats.is_(None)))
            if category:
                q = q.filter(Employer.exempt_category == category)
            q = q.order_by(Employer.lca_count.desc().nullslast())
            if top:
                q = q.limit(top)

        tasks = [
            {
                "id": e.id,
                "slug": e.slug,
                "name": e.name,
                "ats_config": dict(e.ats_config or {}),
                "tenants": tenant_guesses(e),
            }
            for e in q.all()
        ]

    results: list[dict] = []
    # Detected tenants are real Workday sites, not guesses that mostly 422:
    # nearly every probe lands, so fewer at once keeps Workday from answering 429.
    with ThreadPoolExecutor(max_workers=3 if detected else workers) as pool:
        futures = [pool.submit(_resolve_one, t) for t in tasks]
        for f in as_completed(futures):
            results.append(f.result())

    # The LCA data lists some organizations under several legal names ("washington-university"
    # and "washington-university-in-st-louis"), and they resolve to one job
    # board. Left alone, every posting gets crawled and shown twice. The rows are
    # genuinely distinct legal entities, so we keep them — but only the biggest
    # sponsor of each group owns the endpoint.
    by_endpoint: dict[tuple, dict] = {}
    for r in results:
        if not r["config"]:
            continue
        c = r["config"]
        key = (c["tenant"], c["site"], c["host"])
        incumbent = by_endpoint.get(key)
        if incumbent is None or (r["total"] or 0) > (incumbent["total"] or 0):
            by_endpoint[key] = r
    owners = {id(r) for r in by_endpoint.values()}

    verified: list[tuple[str, str, int]] = []
    now = dt.datetime.now(dt.timezone.utc)
    with session() as s:
        for r in results:
            emp = s.get(Employer, r["id"])
            if r["config"] and id(r) not in owners:
                # Duplicate of another employer's board; don't crawl it twice.
                emp.ats_verified_at = None
                emp.notes = (emp.notes or "") + " [duplicate job board; crawled under sibling entity]"
            elif r["config"]:
                emp.ats = "workday"
                emp.ats_config = r["config"]
                emp.ats_verified_at = now
                c = r["config"]
                verified.append((emp.slug, f"{c['tenant']}/{c['site']}@{c['host']}", r["total"]))
            elif emp.ats == "workday":
                emp.ats_verified_at = None
        s.commit()

    return verified
