"""Add any company and find its job board, H-1B sponsor or not.

The registry used to come only from H-1B filing data. Now a company can also
be added by name, optionally with its careers page URL, from the dashboard,
`jobsmith add-company`, or a list (`jobsmith import-companies`). Setup then
finds where its jobs live, cheapest evidence first:

1. the careers URL itself, when it is already a job-board address
   (boards.greenhouse.io/acme, acme.wd5.myworkdayjobs.com/...);
2. a Greenhouse, Lever or Ashby board found by name (`boards.find_board`);
3. the careers page over plain HTTP: where it redirects and what it links to
   (`atsdetect.quick_detect`);
4. schema.org JobPosting data on the company's own careers site;
5. optionally, a real browser watching the careers page's network traffic.

Whatever is found must pass the same check as everywhere else: a real fetch
returns postings, and the board is identity-checked against the company. A
company whose board can't be found is kept, with a note saying so.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .db import Employer, session

_ATS_HOSTS = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|myworkdayjobs\.com|smartrecruiters\.com|icims\.com|"
                        r"taleo\.net|oraclecloud\.com|csod\.com|successfactors|workable\.com|jobvite\.com", re.I)


def _registrable(host: str) -> str:
    from .domains import _registrable as reg

    return reg(host)


def add(name: str, url: str | None = None) -> dict:
    """Create the company (or find it if it exists). Returns {id, slug, created}."""
    from .profile import slugify
    from .registry import norm

    name = re.sub(r"\s+", " ", (name or "").strip())
    if not name:
        raise ValueError("A company name is required.")
    url = (url or "").strip() or None
    if url and not re.match(r"https?://", url):
        url = "https://" + url
    domain = None
    if url:
        host = urlparse(url).netloc.lower()
        if not host:
            raise ValueError("That URL doesn't look right.")
        # A job-board address says where the jobs are, not who the company is.
        if not _ATS_HOSTS.search(host):
            domain = _registrable(host)
    with session() as s:
        key = norm(name)
        existing = next((e for e in s.query(Employer).filter(Employer.name.ilike(name)).all()), None) or next(
            (e for e in s.query(Employer).filter(Employer.domain == domain).all() if domain), None) or next(
            (e for e in s.query(Employer).all() if norm(e.name) == key), None)
        if existing:
            # A URL the user gives beats one found automatically.
            if url:
                existing.careers_url = url
            if domain and not existing.domain:
                existing.domain = domain
            s.commit()
            return {"id": existing.id, "slug": existing.slug, "created": False}
        taken = {sl for (sl,) in s.query(Employer.slug)}
        slug = base = slugify(name)[:110] or "company"
        i = 2
        while slug in taken:
            slug, i = f"{base}-{i}", i + 1
        emp = Employer(slug=slug, name=name, domain=domain, careers_url=url, source="user",
                       exempt_category="unknown", exempt_confidence=0.0,
                       exempt_evidence=["added by you; no H-1B filing data"], setup_note="Waiting to find its job board")
        s.add(emp)
        s.commit()
        return {"id": emp.id, "slug": emp.slug, "created": True}


def _note(emp_id: int, text: str) -> None:
    with session() as s:
        e = s.get(Employer, emp_id)
        e.setup_note = text[:300]
        s.commit()


def _try(emp: dict, ats: str, config: dict) -> tuple[dict, int] | None:
    """Resolve and verify one candidate board: (config, postings) or None."""
    from . import connectors
    from .registry import _resolve_one

    if ats == "workday":
        # Workday needs the shard probe and the identity check discovery uses.
        r = _resolve_one({"id": emp["id"], "slug": emp["slug"], "name": emp["name"], "ats_config": config, "tenants": []})
        return (r["config"], r["total"] or 0) if r.get("config") else None
    conn = connectors.get(ats)
    if conn is None:
        return None
    try:
        resolved = conn.resolve(dict(config), {"name": emp["name"], "domain": emp["domain"], "slug": emp["slug"]})
        if not resolved:
            return None
        jobs = conn.fetch(resolved, limit=1)
        return (resolved, len(jobs)) if jobs else None
    except Exception:
        return None


def _safe(fn, *args):
    """One discovery step; a network hiccup in it moves on to the next step
    instead of failing the whole setup."""
    try:
        return fn(*args)
    except Exception:
        return None


def setup(emp_id: int, deep: bool = False, crawl: bool = True) -> dict:
    """Find, verify and (optionally) crawl the company's job board."""
    from . import atsdetect, boards

    with session() as s:
        e = s.get(Employer, emp_id)
        emp = {"id": e.id, "slug": e.slug, "name": e.name, "domain": e.domain, "url": e.careers_url,
               "ats": e.ats, "config": dict(e.ats_config or {}), "verified": e.ats_verified_at is not None}
    if emp["verified"]:
        found = (emp["ats"], emp["config"], 0, "already set up")
    else:
        found = None
        _note(emp_id, "Looking for its job board…")
        tried: list[str] = []
        # 1. The careers URL is itself a job-board address.
        if emp["url"]:
            d = atsdetect._from_url(emp["url"])
            if d and d.ats:
                tried.append(f"the link ({d.ats})")
                hit = _try(emp, d.ats, d.config)
                if hit:
                    found = (d.ats, hit[0], hit[1], "from the careers link")
        # 2. A Greenhouse / Lever / Ashby board by name.
        if not found:
            tried.append("Greenhouse, Lever and Ashby")
            b = _safe(boards.find_board, emp["name"], emp["domain"])
            if b:
                found = (b["ats"], b["config"], b["jobs"], f"{b['ats']} board '{b['board_name']}'")
        # 3. The careers page over plain HTTP.
        if not found and emp["domain"]:
            tried.append("the careers page")
            with httpx.Client(headers={"User-Agent": atsdetect.QUICK_UA}, follow_redirects=True) as client:
                d = _safe(atsdetect.quick_detect, emp["domain"], client)
            if d and d.ats:
                hit = _try(emp, d.ats, d.config)
                if hit:
                    found = (d.ats, hit[0], hit[1], f"careers page links to {d.ats}")
        # 4. schema.org JobPosting data on its own site.
        if not found and (emp["domain"] or emp["url"]):
            tried.append("JobPosting data")
            hit = _try(emp, "jsonld", {"start": emp["url"]} if emp["url"] else {})
            if hit:
                found = ("jsonld", hit[0], hit[1], "JobPosting data on its careers site")
        # 5. A browser, for careers pages that only reveal their ATS in JS.
        if not found and deep and emp["domain"]:
            tried.append("a browser")
            from playwright.sync_api import sync_playwright

            def browse(domain):
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(args=["--no-sandbox"])
                    try:
                        return atsdetect.detect_for(domain, browser)
                    finally:
                        browser.close()

            d = _safe(browse, emp["domain"])
            if d and d.ats:
                hit = _try(emp, d.ats, d.config)
                if hit:
                    found = (d.ats, hit[0], hit[1], f"careers page uses {d.ats}")
        if not found:
            hint = "" if emp["url"] or emp["domain"] else " Add its careers page URL and try again."
            _note(emp_id, f"No job board found (tried {', '.join(tried)}).{hint}")
            return {"slug": emp["slug"], "status": "not_found", "tried": tried}
        ats, config, _n, how = found
        with session() as s:
            e = s.get(Employer, emp_id)
            e.ats, e.ats_config, e.ats_verified_at = ats, config, dt.datetime.now(dt.timezone.utc)
            s.commit()
    ats, config, _n, how = found
    result = {"slug": emp["slug"], "status": "found", "ats": ats, "how": how, "new_jobs": None}
    if crawl:
        from .ingest import crawl as crawl_employers

        _note(emp_id, f"Found its {ats} board ({how}); fetching jobs…")
        res = crawl_employers(ids=[emp_id], workers=1)
        new = sum(r[1] for r in res)
        err = next((r[3] for r in res if r[3]), None)
        result["new_jobs"] = new
        _note(emp_id, f"Crawl failed: {err}"[:300] if err else f"Set up: {ats} board ({how}), {new} new jobs")
    else:
        _note(emp_id, f"Found its {ats} board ({how})")
    return result


def read_list(path: Path) -> list[tuple[str, str | None]]:
    """Company names (and optional careers URLs) from a .txt (one per line,
    "Name, https://url" allowed) or .csv (a `name` column, optional `url`)."""
    rows: list[tuple[str, str | None]] = []
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() == ".csv":
        reader = csv.DictReader(text.splitlines())
        cols = {c.lower().strip(): c for c in reader.fieldnames or []}
        name_col = cols.get("name") or cols.get("company")
        url_col = cols.get("url") or cols.get("careers_url") or cols.get("website")
        if not name_col:
            raise ValueError(f"{path.name}: needs a 'name' (or 'company') column.")
        for r in reader:
            if (r.get(name_col) or "").strip():
                rows.append((r[name_col].strip(), (r.get(url_col) or "").strip() or None if url_col else None))
    else:
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            m = re.match(r"(.+?)\s*[,\t]\s*(https?://\S+|\S+\.\S+)$", line)
            rows.append((m.group(1), m.group(2)) if m else (line, None))
    return rows
