"""JSON API for the Next.js dashboard.

Kept separate from web.py (the server-rendered pages) so the dashboard has a
clean data contract. Mounted under /api by web.py.
"""

from __future__ import annotations

import datetime as _dt
import functools
import re
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy import case, func, true

from . import connectors, eligibility, factgen
from . import profile as profile_mod
from . import resume_import
from . import settings as settings_mod
from .db import Application, Employer, Job, job_is_open, session

router = APIRouter(prefix="/api")

CAP_EXEMPT = ["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research"]
CATEGORIES = CAP_EXEMPT + ["cap_subject", "unknown"]


def _by_category(query, category: str):
    """`category` narrows the feed by H-1B status: `sponsors` (the employer
    has filed H-1B LCAs), `cap_exempt` (any of the four lottery-free prongs),
    or one exemption category. Empty means every company."""
    if category == "sponsors":
        return query.filter(Employer.lca_count > 0)
    if category == "cap_exempt":
        return query.filter(Employer.exempt_category.in_(CAP_EXEMPT))
    if category:
        return query.filter(Employer.exempt_category == category)
    return query

# A resume is a few pages; anything larger is a mistake or abuse. Cap it so a
# huge upload can't OOM the worker before we even try to parse it.
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

# A pasted job description; `tailor` only reads the first 6k chars anyway, so
# this just stops an accidental whole-page paste from becoming the request body.
MAX_JD_CHARS = 60_000


@router.get("/overview")
def overview():
    with session() as s:
        employers = s.query(Employer).count()
        crawlable = s.query(Employer).filter(Employer.ats_verified_at.isnot(None)).count()
        jobs = s.query(Job).count()
        ok = eligibility.eligible()
        # Postings whose stated restrictions (no sponsorship, citizens only)
        # exclude this user, per their own work-authorization answers.
        disqualified = s.query(Job).filter(~ok).count()
        surfaced = s.query(Job).filter(ok, Job.relevance >= 0.35).count()
        apps = s.query(Application).count()

        by_category = []
        for cat in CATEGORIES:
            emps = s.query(Employer).filter_by(exempt_category=cat)
            n = emps.count()
            if not n:
                continue
            by_category.append({
                "category": cat,
                "employers": n,
                "sponsors": emps.filter(Employer.lca_count > 0).count(),
                "verified": emps.filter(Employer.ats_verified_at.isnot(None)).count(),
                "jobs": s.query(Job).join(Employer).filter(Employer.exempt_category == cat).count(),
            })

        by_ats = [
            {"ats": ats, "count": count, "has_connector": connectors.get(ats) is not None,
             "verified": s.query(Employer).filter(Employer.ats == ats, Employer.ats_verified_at.isnot(None)).count()}
            for ats, count in s.query(Employer.ats, func.count())
                .filter(Employer.ats.isnot(None))
                .group_by(Employer.ats).order_by(func.count().desc()).all()
        ]

        # Relevance histogram over surfaced jobs.
        buckets = [(0.35, 0.5), (0.5, 0.65), (0.65, 0.8), (0.8, 0.9), (0.9, 1.01)]
        relevance = []
        for lo, hi in buckets:
            c = s.query(Job).filter(ok, Job.relevance >= lo, Job.relevance < hi).count()
            relevance.append({"bucket": f"{lo:.2f}", "lo": lo, "hi": hi, "count": c})

        app_status = [
            {"status": st, "count": c}
            for st, c in s.query(Application.status, func.count()).group_by(Application.status).all()
        ]

        # Top employers by surfaced (relevant, non-disqualified) job count.
        top = (
            s.query(Employer, func.count(Job.id).label("n"))
            .join(Job)
            .filter(ok, Job.relevance >= 0.35)
            .group_by(Employer.id).order_by(func.count(Job.id).desc()).limit(8).all()
        )
        top_employers = [{"slug": e.slug, "name": e.name, "jobs": n, "category": e.exempt_category} for e, n in top]

    return {
        "kpis": {
            "employers": employers, "crawlable": crawlable, "jobs": jobs,
            "surfaced": surfaced, "disqualified": disqualified, "applications": apps,
        },
        "by_category": by_category,
        "by_ats": by_ats,
        "relevance": relevance,
        "app_status": app_status,
        "top_employers": top_employers,
    }


_SKILL_REASON = re.compile(r"^skill: (.+) \(\+[\d.]+\)$")
# "$68,000 - $121,000", "$211.4K - $290.6K", "$150k–$190k"
_PAY = re.compile(
    r"\$\s?(\d{2,3}(?:[.,]\d{1,3})?)\s?([kK]|,000)?\s*(?:-|–|—|to)\s*\$?\s?(\d{2,3}(?:[.,]\d{1,3})?)\s?([kK]|,000)?"
)


def _skill_tags(job: Job) -> list[str]:
    """The words a skill pattern actually matched in this posting ("SQL",
    "Kubernetes"), since the stored reasons are regex patterns, not labels."""
    text = f"{job.title}\n{job.description or ''}"
    tags: list[str] = []
    for r in job.relevance_reasons or []:
        if r.startswith("skills: "):
            # Profile matcher: already the skill names as the profile spells them.
            for t in r[len("skills: "):].split(", "):
                if t and t not in tags:
                    tags.append(t)
            continue
        m = _SKILL_REASON.match(r.removeprefix("rules: "))
        if not m:
            continue
        try:
            hit = re.search(m.group(1), text, re.I)
        except re.error:
            continue
        if hit:
            word = hit.group(0).strip()
            # Keep the posting's own spelling ("PyTorch"); only all-lowercase
            # matches get normalized.
            tag = word if word != word.lower() else (word.upper() if len(word) <= 4 else word.title())
            if tag not in tags:
                tags.append(tag)
    return tags[:4]


def _pay(description: str | None) -> str | None:
    """A posted pay range, normalized to "$68k–$121k". Only annual-looking
    figures (>= $20k) count, so an hourly "$25 - $30" isn't shown as salary."""
    m = _PAY.search(description or "")
    if not m:
        return None

    def k(num: str, unit: str | None) -> float | None:
        v = float(num.replace(",", "")) if unit else None
        if unit and unit.lower() == "k":
            return v
        if unit == ",000":
            return v
        return None

    lo, hi = k(m.group(1), m.group(2)), k(m.group(3), m.group(4) or m.group(2))
    if lo is None or hi is None or lo < 20 or hi < lo:
        return None
    return f"${lo:g}k–${hi:g}k"


@functools.lru_cache(maxsize=1)
def _iso3_abroad() -> frozenset[str]:
    from geonamescache import GeonamesCache

    return frozenset(c["iso3"] for c in GeonamesCache().get_countries().values() if c["iso3"] != "USA")


# Workday tenants often prefix locations with an ISO-3 country code:
# "IND-Trivandrum-Equifax Analytics", "USA-Austin".
_ISO3_PREFIX = re.compile(r"^([A-Z]{3})\s*[-–]")


@functools.lru_cache(maxsize=1)
def _location_patterns() -> tuple[re.Pattern, re.Pattern]:
    """(US marker, non-US place) patterns. US state names come first in the
    check so "New Mexico", "New Jersey" and "Georgia" aren't read as abroad."""
    from geonamescache import GeonamesCache

    gc = GeonamesCache()
    states = [v["name"] for v in gc.get_us_states().values()]
    codes = list(gc.get_us_states().keys())
    us = re.compile(
        r"\b(United States|USA|U\.S\.A?\.?|US|" + "|".join(map(re.escape, states)) + r")\b"
        + r"|,\s*(" + "|".join(codes) + r")\b"
        # "Austin TX", "Boston MA 02115": a trailing state code, no comma.
        + r"|\s(" + "|".join(codes) + r")(?:\s+\d{5})?\s*$"
    )
    countries = [c["name"] for c in gc.get_countries().values() if c["iso"] != "US"]
    # The dataset's spellings aren't always the everyday ones: it has "The
    # Netherlands" and "Czechia", while postings say "Netherlands" and "Czech
    # Republic".
    countries += [n[4:] for n in countries if n.startswith("The ")]
    countries += ["Czech Republic", "Korea", "Great Britain", "Britain", "UAE", "Türkiye", "Holland", "Deutschland"]
    # Country names in any case ("Bangalore, INDIA"); the short region codes
    # stay case-sensitive so ordinary words can't trip them.
    abroad = re.compile(
        r"(?i:\b(?:" + "|".join(map(re.escape, sorted(countries, key=len, reverse=True)))
        + r"|England|Scotland|Europe)\b)|\b(?:UK|EMEA|APAC|LATAM)\b"
    )
    return us, abroad


def _outside_us(location: str | None) -> bool:
    """True when a posting is clearly outside the US. An H-1B only covers US
    work, so these are noise for this app's user. Unknown or bare-city
    locations are kept: dropping a real US job is worse than showing one extra."""
    if not location:
        return False
    m = _ISO3_PREFIX.match(location)
    if m:
        return m.group(1) in _iso3_abroad()
    us, abroad = _location_patterns()
    if us.search(location):
        return False
    return bool(abroad.search(location))


def _title_words(title: str) -> frozenset[str]:
    from .match import _tokens

    return frozenset(_tokens(title))


def _passed_signals(s) -> dict:
    """What the user has passed on: title word-sets and per-employer counts."""
    rows = s.query(Job.title, Job.employer_id).filter(Job.hidden.is_(True)).all()
    emp: dict[int, int] = {}
    for _, e in rows:
        emp[e] = emp.get(e, 0) + 1
    return {"titles": [_title_words(t) for t, _ in rows if t], "employers": emp}


def _pass_penalty(job: Job, passed: dict) -> float:
    """Pass learns: a posting whose title resembles ones the user passed on
    (Jaccard of title words) sinks by up to 0.3, and an employer they keep
    passing on sinks a little per pass (capped)."""
    if not passed["titles"] and not passed["employers"]:
        return 0.0
    words = _title_words(job.title)
    sim = max((len(words & t) / len(words | t) for t in passed["titles"] if words | t), default=0.0)
    title_pen = 0.3 * sim if sim >= 0.5 else 0.0
    emp_pen = min(0.15, 0.05 * passed["employers"].get(job.employer_id, 0))
    return title_pen + emp_pen


# Each further posting from the same employer ranks a little lower, so a
# company with 40 equally strong matches doesn't fill the first screen.
_REPEAT_PENALTY = 0.04


@router.get("/jobs")
def jobs(q: str = "", min_score: float = 0.35, category: str = "", remote: bool = False,
         include_risky: bool | None = None, sort: str = "relevance", limit: int = 100,
         include_hidden: bool = False, us_only: bool = True, profile: str | None = None,
         levels: str = "", include_excluded: bool = False, saved_only: bool = False):
    pid = profile or profile_mod.default_id()
    with session() as s:
        # The selected profile's match, falling back to `relevance` for rows
        # scored before that profile existed.
        rel = func.coalesce(Job.scores[pid].as_float(), Job.relevance) if pid else Job.relevance
        query = (
            s.query(Job, rel.label("match")).join(Employer)
            # `include_excluded` shows postings whose restrictions rule this
            # user out, labeled as such, for when they want to see them anyway.
            # Saved jobs are shown whatever the other filters say: the user
            # picked them.
            .filter(true() if (include_excluded or saved_only) else eligibility.eligible(),
                    true() if saved_only else rel >= min_score, job_is_open())
        )
        if not include_hidden:
            query = query.filter(Job.hidden.isnot(True), Employer.hidden.isnot(True))
        if saved_only:
            query = query.filter(Job.saved.is_(True))
        if q:
            query = query.filter(Job.title.ilike(f"%{q}%"))
        if not saved_only:
            query = _by_category(query, category)
        if remote:
            query = query.filter(Job.remote.is_(True))
        if saved_only:
            include_risky = True
        # Clearance-gated labs: shown by default only to users that citizens-only
        # restrictions don't exclude.
        if include_risky is None:
            include_risky = "US citizens only" not in eligibility.blocked_reasons()
        if not include_risky:
            query = query.filter(Employer.citizenship_risk.is_(False))

        if sort == "recent":
            # Newest first. posted_at is approximate for Workday relative dates;
            # rows without a parseable date sort last, then by relevance.
            order = (Job.posted_at.desc().nullslast(), rel.desc(), Job.id)
        else:
            order = (rel.desc(), Job.posted_at.desc().nullslast(), Job.id)
        # Over-fetch: the location filter and employer spreading below drop or
        # reorder rows, and the page should still be full.
        fetched = query.order_by(*order).limit(min(limit * 4, 2000)).all()
        match = {j.id: float(m or 0) for j, m in fetched}
        rows = [j for j, _ in fetched]
        if us_only:
            rows = [j for j in rows if not _outside_us(j.location)]
        wanted = {x for x in levels.split(",") if x}
        if wanted:
            from .match import job_level

            rows = [j for j in rows if job_level(j.title) in wanted]
        if sort != "recent":
            passed = _passed_signals(s)
            seen: dict[int, int] = {}
            ranked = []
            for i, j in enumerate(rows):
                k = seen.get(j.employer_id, 0)
                seen[j.employer_id] = k + 1
                ranked.append((match[j.id] - _REPEAT_PENALTY * k - _pass_penalty(j, passed), -i, j))
            rows = [j for _, _, j in sorted(ranked, key=lambda t: (t[0], t[1]), reverse=True)]
        rows = rows[:limit]

        applied = {a.job_id: a.status for a in s.query(Application).all()}
        blocked = eligibility.blocked_reasons()
        return [
            {
                "id": j.id, "title": j.title, "employer": j.employer.name,
                # What the posting says about work authorization, and which of
                # those statements rule this user out (shown, not just hidden,
                # when the user has widened the filters).
                "signals": j.signals or [], "saved": bool(j.saved),
                "excludes_you": eligibility.excluding_signals(j.signals, blocked),
                "employer_slug": j.employer.slug, "category": j.employer.exempt_category,
                "cap_exempt": j.employer.exempt_category in CAP_EXEMPT,
                "location": j.location, "remote": j.remote, "relevance": round(match[j.id], 2),
                "posted_on": j.posted_on, "url": j.url, "ats": j.employer.ats,
                "clearance": j.employer.citizenship_risk, "lca": j.employer.lca_count,
                "queued": j.id in applied,
                "app_status": applied.get(j.id),
                "posted_at": j.posted_at.isoformat() if j.posted_at else None,
                "tags": _skill_tags(j),
                "pay": _pay(j.description),
                "domain": j.employer.domain,
                "level": _level(j.title),
                "autofill": _can_autofill(j.url),
            }
            for j in rows
        ]


def _can_autofill(url: str) -> bool:
    """Whether the agent can fill this posting's form: not account-gated, or
    Workday with account creation set up."""
    from .autofill import account_required

    return account_required(url or "") is None


def _level(title: str) -> str:
    from .match import job_level

    return job_level(title)


@router.get("/jobs/{job_id}")
def job_detail(job_id: int):
    """Everything the job panel shows: the posting's facts, its description as
    safe text blocks, work-authorization indicators and application state."""
    from . import jobdetail

    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        e = j.employer
        app = s.query(Application).filter_by(job_id=j.id).one_or_none()
        blocked = eligibility.blocked_reasons()
        return {
            "id": j.id, "title": j.title, "url": j.url, "location": j.location, "remote": j.remote,
            "posted_on": j.posted_on, "posted_at": j.posted_at.isoformat() if j.posted_at else None,
            "pay": _pay(j.description), "level": _level(j.title), "tags": _skill_tags(j),
            "relevance": round(float((j.scores or {}).get(profile_mod.default_id() or "", j.relevance or 0) or 0), 2),
            "facts": jobdetail.facts(j.title, j.description, j.location, j.remote),
            "described": bool(j.description),
            "blocks": jobdetail.blocks(j.description),
            "signals": j.signals or [], "excludes_you": eligibility.excluding_signals(j.signals, blocked),
            "hidden": bool(j.hidden), "saved": bool(j.saved),
            "app_status": app.status if app else None, "autofill": _can_autofill(j.url),
            "employer": {
                "name": e.name, "slug": e.slug, "domain": e.domain, "ats": e.ats,
                "city": e.city, "state": e.state, "lca": e.lca_count, "median_wage": e.lca_median_wage,
                "cap_exempt": e.exempt_category in CAP_EXEMPT, "category": e.exempt_category,
                "clearance": e.citizenship_risk, "hidden": bool(e.hidden),
            },
        }


@router.post("/jobs/{job_id}/describe")
def describe_job(job_id: int):
    """Fetch a listing-only posting's description now, so the panel can show it."""
    from .ingest import fill_description

    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        if getattr(connectors.get(j.employer.ats), "fetch_one", None) is None:
            return JSONResponse({"error": f"jobsmith can't read single postings from {j.employer.ats or 'this job board'} yet. Open the original posting to read it."}, status_code=501)
        try:
            ok = fill_description(j, s)
        except Exception as exc:
            return JSONResponse({"error": f"couldn't read the posting: {str(exc)[:200]}"}, status_code=502)
        s.commit()
    if ok == "blocked":
        return JSONResponse({"error": "The job board is showing a bot check right now, so the description can't be read. Open the original posting instead."}, status_code=502)
    if ok is not True:
        return JSONResponse({"error": "The job board didn't return a description for this posting."}, status_code=502)
    return job_detail(job_id)


@router.post("/jobs/{job_id}/save")
def save_job(job_id: int, body: dict | None = None):
    saved = True if body is None else bool(body.get("saved", True))
    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        j.saved = saved
        s.commit()
    return {"job_id": job_id, "saved": saved}


@router.post("/employers/{slug}/hide")
def hide_employer(slug: str, body: dict | None = None):
    """Hide (or, with {"hidden": false}, restore) every posting from a company."""
    hidden = True if body is None else bool(body.get("hidden", True))
    with session() as s:
        e = s.query(Employer).filter_by(slug=slug).one_or_none()
        if e is None:
            return JSONResponse({"error": "no such company"}, status_code=404)
        e.hidden = hidden
        s.commit()
    return {"slug": slug, "hidden": hidden}


@router.get("/jobs/{job_id}/outreach")
def get_outreach(job_id: int):
    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        return j.outreach or {}


@router.post("/jobs/{job_id}/outreach")
def make_outreach(job_id: int, profile: str | None = None):
    """Contact searches (recruiters, hiring manager, alumni) and drafted
    messages for one posting. Re-running replaces the drafts."""
    from . import networking

    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        company, title, desc = j.employer.name, j.title, j.description
    try:
        out = networking.outreach(profile_mod.load(profile), company, title, desc)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)
    with session() as s:
        s.get(Job, job_id).outreach = out
        s.commit()
    return out


@router.post("/jobs/{job_id}/pass")
def pass_job(job_id: int, body: dict | None = None):
    """Hide (or, with {"hidden": false}, restore) a posting in the feed."""
    hidden = True if body is None else bool(body.get("hidden", True))
    with session() as s:
        j = s.get(Job, job_id)
        if j is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
        j.hidden = hidden
        s.commit()
    return {"job_id": job_id, "hidden": hidden}


@router.get("/employers")
def employers(
    only_verified: bool = False,
    q: str | None = None,
    state: str | None = None,
    city: str | None = None,
    category: str = "",
    limit: int = 300,
):
    with session() as s:
        query = (
            s.query(Employer, func.count(Job.id).label("n"))
            .outerjoin(Job).group_by(Employer.id)
        )
        if only_verified:
            query = query.filter(Employer.ats_verified_at.isnot(None))
        query = _by_category(query, category)
        if state:
            query = query.filter(Employer.state == state)
        if city:
            # City casing is inconsistent in the source ("NEW YORK" vs "New
            # York"), so match case-insensitively.
            query = query.filter(Employer.city.ilike(city))
        if q:
            like = f"%{q.strip()}%"
            query = query.filter(Employer.name.ilike(like) | Employer.city.ilike(like))
        # Companies the user added come first: they're the ones they care about.
        rows = (query.order_by((Employer.source == "user").desc(), Employer.lca_count.desc().nullslast(), Employer.name)
                .limit(limit).all())
        return [
            {
                "slug": e.slug, "name": e.name, "category": e.exempt_category,
                "added_by_you": e.source == "user", "setup_note": e.setup_note,
                "cap_exempt": e.exempt_category in CAP_EXEMPT,
                "state": e.state, "city": e.city, "lca": e.lca_count,
                "median_wage": e.lca_median_wage, "ats": e.ats,
                "verified": e.ats_verified_at is not None, "clearance": e.citizenship_risk,
                "confidence": e.exempt_confidence, "jobs": n,
            }
            for e, n in rows
        ]


@router.post("/employers")
def add_employer(body: dict, background: BackgroundTasks):
    """Add any company by name (and optionally its careers URL), then find its
    job board and fetch its jobs in the background."""
    from . import companies

    try:
        c = companies.add(body.get("name") or "", body.get("url"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    background.add_task(_bg, companies.setup, c["id"], bool(body.get("deep")))
    return c


@router.post("/employers/{slug}/setup")
def setup_employer(slug: str, body: dict, background: BackgroundTasks):
    """Look for a company's job board again (optionally with a browser, or a
    newly given careers URL)."""
    from . import companies

    with session() as s:
        e = s.query(Employer).filter_by(slug=slug).one_or_none()
        if e is None:
            return JSONResponse({"error": "no such company"}, status_code=404)
        if body.get("url"):
            companies.add(e.name, body["url"])
        e.setup_note = "Waiting to find its job board"
        s.commit()
        emp_id = e.id
    background.add_task(_bg, companies.setup, emp_id, bool(body.get("deep")))
    return {"ok": True}


@router.get("/employer_facets")
def employer_facets():
    """Distinct states and their cities, for the registry's filter dropdowns.
    City casing is normalized so "NEW YORK" and "New York" collapse to one."""
    with session() as s:
        rows = (
            s.query(Employer.state, Employer.city)
            .filter(Employer.state.isnot(None))
            .all()
        )
    cities: dict[str, dict[str, str]] = {}
    for st, c in rows:
        if c and c.strip():
            cities.setdefault(st, {})[c.strip().lower()] = c.strip().title()
    return {
        "states": sorted(cities.keys()),
        "cities": {st: sorted(set(d.values())) for st, d in cities.items()},
    }


@router.get("/map")
def map_points(only_verified: bool = False, category: str = ""):
    """Employers with a US state, for plotting. Kept lean — the map draws
    thousands of dots, so no descriptions or wages here."""
    with session() as s:
        q = (
            s.query(Employer, func.count(Job.id).label("n"))
            .outerjoin(Job, (Job.employer_id == Employer.id) & eligibility.eligible())
            .filter(Employer.state.isnot(None))
            .group_by(Employer.id)
        )
        if only_verified:
            q = q.filter(Employer.ats_verified_at.isnot(None))
        q = _by_category(q, category)
        return [
            {
                "slug": e.slug, "name": e.name, "state": e.state, "city": e.city,
                "lat": e.lat, "lng": e.lng,
                "category": e.exempt_category, "verified": e.ats_verified_at is not None,
                "clearance": e.citizenship_risk, "lca": e.lca_count, "jobs": n,
            }
            for e, n in q.all()
        ]


@router.get("/company/{slug}")
def company(slug: str):
    """Employer detail + the relevant roles we've crawled for them."""
    with session() as s:
        e = s.query(Employer).filter_by(slug=slug).one_or_none()
        if e is None:
            return {"error": "not found"}
        jobs = (
            s.query(Job).filter_by(employer_id=e.id)
            .filter(eligibility.eligible())
            .order_by(Job.relevance.desc().nullslast()).all()
        )
        # What this company's open postings say about work authorization,
        # across all of them (not only those shown to this user).
        # job_is_open() refers to the employer row, so join it explicitly (an
        # implicit reference cross-joins every employer).
        open_rows = (s.query(Job.signals).join(Employer)
                     .filter(Job.employer_id == e.id, job_is_open(), Job.description.isnot(None)).all())
        tally: dict[str, int] = {}
        for (sig,) in open_rows:
            for code in sig or []:
                tally[code] = tally.get(code, 0) + 1
        blocked = eligibility.blocked_reasons()
        return {
            "work_auth": {"postings": len(open_rows), "signals": tally,
                          "excludes_you": eligibility.excluding_signals(list(tally), blocked)},
            "employer": {
                "slug": e.slug, "name": e.name, "category": e.exempt_category,
                "cap_exempt": e.exempt_category in CAP_EXEMPT,
                "state": e.state, "city": e.city, "lca": e.lca_count,
                "median_wage": e.lca_median_wage, "ats": e.ats, "domain": e.domain,
                "verified": e.ats_verified_at is not None, "clearance": e.citizenship_risk,
                "confidence": e.exempt_confidence, "evidence": e.exempt_evidence or [],
                "notes": e.notes,
            },
            "matched_jobs": [
                {"id": j.id, "title": j.title, "location": j.location, "remote": j.remote,
                 "relevance": round(j.relevance or 0, 2), "posted_on": j.posted_on, "url": j.url,
                 "signals": j.signals or []}
                for j in jobs
            ],
        }


# Small in-process cache so re-opening a company page doesn't re-hit the ATS.
_live_cache: dict[str, tuple[float, list]] = {}
_LIVE_TTL = 600  # seconds


@router.get("/company/{slug}/live")
def company_live(slug: str, limit: int = 400):
    """Every open posting on the employer's real job board, fetched live
    (listings only — no descriptions — so it's fast). This is the true full
    list; the crawler only keeps the roles relevant to the user."""
    import time as _time

    from . import connectors

    cached = _live_cache.get(slug)
    if cached and _time.time() - cached[0] < _LIVE_TTL:
        return {"jobs": cached[1], "cached": True}

    with session() as s:
        e = s.query(Employer).filter_by(slug=slug).one_or_none()
        if e is None or not e.ats or not e.ats_config or e.ats_verified_at is None:
            return {"jobs": [], "error": "no live job board on record"}
        conn = connectors.get(e.ats)
        if conn is None:
            return {"jobs": [], "error": f"no connector for {e.ats}"}
        config = dict(e.ats_config)

    try:
        raw = conn.fetch(config, limit=limit, descriptions=False)
    except Exception as exc:
        return {"jobs": [], "error": str(exc)[:120]}

    jobs = [{"title": r.title, "location": r.location, "url": r.url, "remote": r.remote} for r in raw]
    _live_cache[slug] = (_time.time(), jobs)
    return {"jobs": jobs, "cached": False}


@router.get("/applications")
def applications():
    with session() as s:
        apps = s.query(Application).order_by(Application.created_at.desc()).all()
        return [
            {
                "job_id": a.job_id, "title": a.job.title, "employer": a.job.employer.name,
                "status": a.status, "url": a.job.url, "has_resume": bool(a.resume_path),
                "updated_at": a.updated_at.isoformat() if a.updated_at else None,
                "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None,
                "has_form": bool(a.form),
                "needs_review": sum(1 for f in (a.form or []) if f.get("needs_review")),
                "log": a.log or [],
            }
            for a in apps
        ]


# Statuses the user sets by hand once an application has left the agent's hands.
TRACKED_STATUSES = {"submitted", "assessment", "interview", "offer", "rejected", "closed", "withdrawn"}
# A run that hasn't updated in this long died with its worker (uvicorn --reload
# restarts on every source edit), so a new run may replace it.
STALE_RUN = _dt.timedelta(minutes=10)


# How an email reads on an application's timeline, by its inbox kind.
_EMAIL_LINE = {
    "confirmation": "{co} confirmed they got your application.",
    "interview": "{co} invited you to interview.",
    "assessment": "{co} sent you an assessment.",
    "rejection": "{co} decided not to move forward.",
    "offer": "{co} made you an offer.",
    "closed": "{co} closed the position.",
    "recruiter": "A recruiter at {co} wrote to you.",
    "reminder": "{co} reminded you about the application.",
    "verification": "{co} sent a verification email.",
}
# How a status change reads. "filling" is the agent starting; the rest are
# where it ended up, or the user tracking the application by hand.
_STATUS_LINE = {
    "tailoring": "I started applying.",
    "filling": "I started applying.",
    "resume_review": "I tailored your resume. It's waiting for you to approve the edits.",
    "filled": "I filled in the application. It's waiting for your review.",
    "needs_user": "I need you to finish this one.",
    "stopped": "You stopped the application. Nothing was sent.",
    "error": "Something went wrong while applying.",
    "submitting": "I'm submitting it.",
    "submitted": "I sent it.",
    "assessment": "Moved to assessment.",
    "interview": "Moved to interview.",
    "offer": "Moved to offer.",
    "rejected": "Marked as rejected.",
    "withdrawn": "You withdrew.",
    "closed": "Marked as closed.",
}


def _timeline(a, emails: list) -> list[dict]:
    """The application's story, oldest first: the agent's status changes,
    the user's tracking, and every email matched to the job."""
    co = a.job.employer.name
    items: list[dict] = []
    started = False
    for ev in a.events or []:
        st = ev.get("status")
        if ev.get("by") == "email":
            continue  # the email itself is on the timeline
        if st in ("tailoring", "filling"):
            text = "I started applying." if not started else "I started applying again."
            started = True
        elif st == "submitting":
            continue
        else:
            text = _STATUS_LINE.get(st, f"Status: {st}.")
            if ev.get("by") == "you" and st in ("assessment", "interview", "offer", "rejected", "closed"):
                text = f"You marked it as {st.replace('_', ' ')}."
        item = {"at": ev.get("at"), "text": text, "status": st}
        if st in ("needs_user", "error") and ev.get("text"):
            item["detail"] = ev["text"]
        if st in ("filled", "submitted"):
            item["link"] = "answers"
        items.append(item)
    # Applications from before events were recorded: rebuild the two
    # moments the table does know.
    if not started and a.created_at:
        items.append({"at": a.created_at.isoformat(), "text": "I started applying.", "status": "filling"})
    if a.submitted_at and not any(i["status"] == "submitted" for i in items):
        items.append({"at": a.submitted_at.isoformat(), "text": "I sent it.", "status": "submitted", "link": "answers"})
    for m in emails:
        items.append({"at": m.received_at.isoformat() if m.received_at else None,
                      "text": _EMAIL_LINE.get(m.kind, "Email from {co}: " + (m.subject or "")[:120]).format(co=co),
                      "email_id": m.id, "status": m.kind})
    return sorted(items, key=lambda i: i["at"] or "")


@router.get("/applications/{job_id}")
def application_detail(job_id: int):
    from . import jobdetail
    from .db import InboxMessage

    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None:
            return JSONResponse({"error": "no application for this job"}, status_code=404)
        emails = s.query(InboxMessage).filter_by(job_id=job_id).order_by(InboxMessage.received_at).all()
        return {
            "job_id": a.job_id, "title": a.job.title, "employer": a.job.employer.name,
            "ats": a.job.employer.ats, "url": a.job.url, "form_url": a.form_url,
            "status": a.status, "has_resume": bool(a.resume_path),
            "has_screenshot": bool(a.screenshot_path and Path(a.screenshot_path).exists()),
            "form": a.form or [], "blockers": a.blockers or [],
            "ats_score": a.ats_score, "ats_missing": a.ats_missing or [],
            "profile_id": a.profile_id, "tailoring": a.tailoring or {},
            "resume_approved": bool(a.resume_approved),
            "cover_letter": a.cover_letter,
            "has_cover_letter_pdf": bool(a.cover_letter_path and Path(a.cover_letter_path).exists()),
            # The posting as it read when we applied: postings get taken down,
            # and the description is what an interview will be about.
            "description": a.job.description,
            "updated_at": a.updated_at.isoformat() if a.updated_at else None,
            "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None,
            "log": a.log or [],
            "progress": a.progress or {}, "stop_requested": bool(a.stop_requested),
            "location": a.job.location, "employer_slug": a.job.employer.slug, "domain": a.job.employer.domain,
            "timeline": _timeline(a, emails),
            "emails": [{"id": m.id, "subject": m.subject, "kind": m.kind, "unread": m.read_at is None,
                        "received_at": m.received_at.isoformat() if m.received_at else None} for m in reversed(emails)],
            "notes": a.notes or "",
            "description_blocks": jobdetail.blocks(a.job.description),
            "applied_with": settings_mod.application_email(),
            "resume_pages": _resume_page_count(a.resume_path),
            "employer_account": _employer_account(a.job.url),
        }


def _resume_page_count(path: str | None) -> int:
    """Pages in the tailored resume's preview (0: show the PDF instead)."""
    from . import resume as resume_mod

    if not path or not Path(path).exists():
        return 0
    try:
        return len(resume_mod.preview_pages(path))
    except Exception:
        return 0


def _employer_account(url: str | None) -> dict | None:
    """The account the agent created on this employer's job site (Workday),
    so the user can sign in to check on the application."""
    from . import autofill, workday_apply

    if not url or not autofill.is_workday(url):
        return None
    acc = workday_apply._accounts().get(workday_apply.tenant_key(url))
    return {"email": acc.get("email"), "created_at": acc.get("created_at"), "verified": acc.get("verified")} if acc else None


@router.post("/applications/{job_id}/stop")
def stop_application(job_id: int):
    """"Stop applying": the agent stops before its next field and never
    submits after this."""
    from . import autofill

    if not autofill.request_stop(job_id):
        return JSONResponse({"error": "This application isn't running."}, status_code=409)
    return {"ok": True}


@router.get("/applications/{job_id}/screenshot")
def application_screenshot(job_id: int):
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        path = a.screenshot_path if a else None
    if not path or not Path(path).exists():
        return JSONResponse({"error": "no screenshot"}, status_code=404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.put("/applications/{job_id}/resume")
def edit_resume(job_id: int, body: dict, background: BackgroundTasks):
    """Edit tailored bullets ({fact_id, rephrased} or {fact_id, remove: true}),
    headline or summary; re-renders the PDF. With {"approve": true} it also
    approves the resume and resumes an autofill that was waiting on it."""
    from . import apply as apply_mod

    try:
        if body.get("bullets") or "headline" in body or "summary" in body:
            apply_mod.rerender(job_id, body)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    if body.get("approve"):
        return approve_resume(job_id, background)
    return {"job_id": job_id, "saved": True}


@router.post("/applications/{job_id}/approve")
def approve_resume(job_id: int, background: BackgroundTasks):
    from . import autofill

    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None:
            return JSONResponse({"error": "no application for this job"}, status_code=404)
        waiting = a.status == "resume_review"
        a.resume_approved = True
        a.log = (a.log or []) + ["resume edits approved"]
        s.commit()
    if waiting:
        autofill._log(job_id, status="filling", msg="continuing autofill after approval")
        background.add_task(_bg, autofill.prepare, job_id, None, None)
    return {"job_id": job_id, "resume_approved": True, "status": "filling" if waiting else None}


@router.put("/applications/{job_id}/cover_letter")
def edit_cover_letter(job_id: int, body: dict):
    from . import coverletter

    text = (body.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "text is required"}, status_code=400)
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None:
            return JSONResponse({"error": "no application for this job"}, status_code=404)
        slug, pid = f"{a.job.employer.slug}-{job_id}", a.profile_id
    path = coverletter.render_pdf(profile_mod.load(pid), text, slug, settings_mod.application_email())
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one()
        a.cover_letter, a.cover_letter_path = text, str(path)
        a.log = (a.log or []) + ["cover letter edited"]
        s.commit()
    return {"job_id": job_id, "saved": True}


@router.get("/applications/{job_id}/cover_letter.pdf")
def cover_letter_pdf(job_id: int):
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        path = a.cover_letter_path if a else None
    if not path or not Path(path).exists():
        return JSONResponse({"error": "no cover letter"}, status_code=404)
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.get("/autopilot")
def get_autopilot():
    from . import autopilot

    return autopilot.status()


@router.put("/autopilot")
def put_autopilot(body: dict):
    """Turn autopilot on/off and tune it: daily_cap, min_match (0..1),
    interval_minutes, profile."""
    from . import autopilot

    allowed = {}
    if "enabled" in body:
        allowed["enabled"] = bool(body["enabled"])
    for k, lo, hi in (("daily_cap", 1, 200), ("interval_minutes", 15, 1440)):
        if k in body:
            allowed[k] = max(lo, min(hi, int(body[k])))
    if "min_match" in body:
        allowed["min_match"] = max(0.0, min(1.0, float(body["min_match"])))
    if "profile" in body:
        allowed["profile"] = body["profile"] or None
    settings_mod.save({"autopilot": allowed})
    return autopilot.status()


@router.post("/autopilot/run")
def run_autopilot(background: BackgroundTasks):
    """Run one cycle now (even if autopilot is off)."""
    from . import autopilot

    if autopilot.status()["running"]:
        return JSONResponse({"error": "a cycle is already running"}, status_code=409)
    background.add_task(_bg, autopilot.run_cycle, True)
    return {"started": True}


# Inbox tabs: each is a classifier kind, except "applied" (confirmations),
# "unread" and "drafts".
_INBOX_TAB_KIND = {"applied": "confirmation"}


def _inbox_filter(q, tab: str | None, search: str | None, address: str | None):
    from sqlalchemy import or_

    from .db import InboxMessage

    if tab == "unread":
        q = q.filter(InboxMessage.read_at.is_(None))
    elif tab == "drafts":
        q = q.filter(InboxMessage.draft.isnot(None), InboxMessage.replied_at.is_(None))
    elif tab and tab != "all":
        q = q.filter(InboxMessage.kind == _INBOX_TAB_KIND.get(tab, tab))
    if address:
        q = q.filter(InboxMessage.to_addr == address.lower())
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.filter(or_(InboxMessage.subject.ilike(like), InboxMessage.sender.ilike(like),
                         InboxMessage.company.ilike(like), InboxMessage.body.ilike(like)))
    return q


def _mail_row(r, jobs: dict) -> dict:
    job = jobs.get(r.job_id)
    return {
        "id": r.id, "subject": r.subject, "sender": r.sender, "company": r.company or r.sender,
        "kind": r.kind, "received_at": r.received_at.isoformat() if r.received_at else None,
        "unread": r.read_at is None, "snippet": (r.snippet or "")[:160], "job_id": r.job_id,
        "job": job[0] if job else None, "employer": job[1] if job else None,
        "has_draft": bool(r.draft) and r.replied_at is None, "replied": r.replied_at is not None,
        "code": r.code, "to": r.to_addr,
    }


@router.get("/inbox")
def get_inbox(tab: str = "all", q: str | None = None, address: str | None = None, limit: int = 50, offset: int = 0):
    """One page of the application inbox, filtered server-side, with per-tab
    totals and unread counts for the tab bar."""
    from .db import InboxMessage

    with session() as s:
        base = _inbox_filter(s.query(InboxMessage), tab, q, address)
        total = base.count()
        rows = base.order_by(InboxMessage.received_at.desc()).offset(max(offset, 0)).limit(min(max(limit, 1), 200)).all()
        jobs = {j.id: (j.title, j.employer.name) for j in s.query(Job).filter(Job.id.in_([r.job_id for r in rows if r.job_id]))}
        scope = _inbox_filter(s.query(InboxMessage), None, q, address)
        counts = dict(scope.with_entities(InboxMessage.kind, func.count()).group_by(InboxMessage.kind).all())
        unread = dict(scope.filter(InboxMessage.read_at.is_(None))
                      .with_entities(InboxMessage.kind, func.count()).group_by(InboxMessage.kind).all())
        drafts = scope.filter(InboxMessage.draft.isnot(None), InboxMessage.replied_at.is_(None)).count()
        addresses = [a for (a,) in s.query(InboxMessage.to_addr).filter(InboxMessage.to_addr.isnot(None)).distinct().all()]
        return {
            "messages": [_mail_row(r, jobs) for r in rows], "total": total,
            "counts": {**counts, "all": sum(counts.values()), "drafts": drafts},
            "unread": {**unread, "all": sum(unread.values())},
            "addresses": sorted(addresses),
        }


@router.get("/inbox/summary")
def inbox_summary():
    """The side panel: watcher status, companies applied to, and what needs
    the user next."""
    from . import inbox
    from .db import InboxMessage

    with session() as s:
        applied = {}
        rows = (s.query(Application).join(Job).filter(Application.status.in_(
            ["submitted", "assessment", "interview", "offer"])).order_by(Application.submitted_at.desc().nullslast()).all())
        for a in rows:
            name = a.job.employer.name
            entry = applied.setdefault(name, {"company": name, "count": 0, "employer_slug": a.job.employer.slug,
                                              "status": a.status})
            entry["count"] += 1
        since = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=21)
        todo = (s.query(InboxMessage)
                .filter(InboxMessage.kind.in_(["interview", "assessment", "offer", "reminder", "recruiter", "verification"]),
                        InboxMessage.received_at >= since, InboxMessage.replied_at.is_(None))
                .order_by(InboxMessage.received_at.desc()).limit(8).all())
        jobs = {j.id: (j.title, j.employer.name) for j in s.query(Job).filter(Job.id.in_([r.job_id for r in todo if r.job_id]))}
        waiting = (s.query(Application).join(Job).filter(Application.status.in_(["needs_user", "filled"]))
                   .order_by(Application.updated_at.desc().nullslast()).limit(5).all())
        return {
            "watch": inbox.status(),
            "applied": list(applied.values())[:24], "applied_total": len(rows),
            "up_next": [_mail_row(r, jobs) for r in todo],
            "waiting": [{"job_id": a.job_id, "title": a.job.title, "company": a.job.employer.name, "status": a.status}
                        for a in waiting],
        }


@router.post("/inbox/read")
def mark_inbox_read(body: dict):
    """Mark messages read: given ids, or everything in a tab (`all: true`)."""
    from .db import InboxMessage

    now = _dt.datetime.now(_dt.timezone.utc)
    with session() as s:
        q = s.query(InboxMessage).filter(InboxMessage.read_at.is_(None))
        if body.get("all"):
            q = _inbox_filter(q, body.get("tab"), body.get("q"), body.get("address"))
        else:
            q = q.filter(InboxMessage.id.in_([int(i) for i in body.get("ids") or []]))
        n = q.update({InboxMessage.read_at: now}, synchronize_session=False)
        s.commit()
    return {"marked": n}


@router.post("/inbox/sync")
def sync_inbox(days: int | None = None):
    """Check for new mail now. `days` re-reads that window instead of only
    what arrived since the last check."""
    from . import inbox

    try:
        return inbox.sync(days=days)
    except Exception as exc:
        return JSONResponse({"error": f"inbox sync failed: {str(exc)[:200]}"}, status_code=400)


@router.post("/inbox/test")
def test_inbox():
    from . import inbox

    try:
        return inbox.test_connection()
    except Exception as exc:
        return JSONResponse({"error": f"couldn't connect: {str(exc)[:200]}"}, status_code=400)


@router.get("/inbox/{message_id}")
def get_inbox_message(message_id: int):
    """One email in full. Opening it marks it read."""
    from .db import InboxMessage

    with session() as s:
        r = s.get(InboxMessage, message_id)
        if r is None:
            return JSONResponse({"error": "no such message"}, status_code=404)
        if r.read_at is None:
            r.read_at = _dt.datetime.now(_dt.timezone.utc)
            s.commit()
        job = s.get(Job, r.job_id) if r.job_id else None
        app = s.query(Application).filter_by(job_id=r.job_id).one_or_none() if r.job_id else None
        row = _mail_row(r, {job.id: (job.title, job.employer.name)} if job else {})
        return {**row, "body": r.body or r.snippet, "link": r.link, "draft": r.draft,
                "replied_at": r.replied_at.isoformat() if r.replied_at else None,
                "application_status": app.status if app else None, "job_url": job.url if job else None,
                "no_reply": bool(re.search(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply", r.sender or "", re.I))}


@router.post("/inbox/{message_id}/unread")
def mark_inbox_unread(message_id: int):
    from .db import InboxMessage

    with session() as s:
        r = s.get(InboxMessage, message_id)
        if r is None:
            return JSONResponse({"error": "no such message"}, status_code=404)
        r.read_at = None
        s.commit()
    return {"ok": True}


@router.post("/inbox/{message_id}/draft")
def draft_inbox_reply(message_id: int, profile: str | None = None):
    """Draft a reply with the configured model. Nothing is sent."""
    from . import inbox

    try:
        return {"draft": inbox.draft_reply(message_id, profile)}
    except KeyError:
        return JSONResponse({"error": "no such message"}, status_code=404)
    except Exception as exc:
        return JSONResponse({"error": f"couldn't draft a reply: {str(exc)[:200]}"}, status_code=400)


@router.put("/inbox/{message_id}/draft")
def save_inbox_draft(message_id: int, body: dict):
    from .db import InboxMessage

    with session() as s:
        r = s.get(InboxMessage, message_id)
        if r is None:
            return JSONResponse({"error": "no such message"}, status_code=404)
        r.draft = (body.get("text") or "").strip() or None
        s.commit()
    return {"ok": True}


@router.post("/inbox/{message_id}/send")
def send_inbox_reply(message_id: int, body: dict):
    """Send the reply. Only reachable from the Send button, after the user has
    read the draft."""
    from . import inbox

    text = (body.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "the reply is empty"}, status_code=400)
    if re.search(r"\[[^\]]{3,60}\]", text):
        return JSONResponse({"error": "fill in the [bracketed] placeholders before sending"}, status_code=400)
    try:
        return inbox.send_reply(message_id, text)
    except KeyError:
        return JSONResponse({"error": "no such message"}, status_code=404)
    except Exception as exc:
        return JSONResponse({"error": f"couldn't send: {str(exc)[:200]}"}, status_code=400)


@router.get("/candidate")
def get_candidate():
    """Shared candidate data: contact, work authorization, preferences, apply
    style, plus whether onboarding has been completed."""
    c = profile_mod.candidate()
    return {k: c.get(k) or {} for k in profile_mod.SHARED_KEYS} | {
        "onboarded": bool(c.get("onboarded")),
        "has_profile": not profile_mod.using_example(),
        # What the work-authorization answers rule out; the feed's sponsor
        # filter and clearance toggle start from this.
        "eligibility": {"needs_sponsorship": eligibility.needs_sponsorship(c.get("application_answers") or {}),
                        "blocks": sorted(eligibility.blocked_reasons(c.get("application_answers") or {}))},
    }


@router.put("/candidate")
def put_candidate(body: dict, background: BackgroundTasks):
    """Partial update of the shared candidate data (one onboarding step at a
    time). {"onboarded": true} marks setup finished."""
    updates = {k: body[k] for k in profile_mod.SHARED_KEYS if isinstance(body.get(k), dict)}
    if "onboarded" in body:
        updates["onboarded"] = bool(body["onboarded"])
    profile_mod.save_candidate(updates)
    if "preferences" in updates:
        _rescore_bg(background)
    return get_candidate()


@router.patch("/applications/{job_id}")
def update_application(job_id: int, body: dict):
    """Manual tracker update (e.g. an interview invite arrived by email),
    and/or the user's notes."""
    status = body.get("status")
    if status is not None and status not in TRACKED_STATUSES:
        return JSONResponse({"error": f"status must be one of {sorted(TRACKED_STATUSES)}"}, status_code=400)
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None:
            return JSONResponse({"error": "no application for this job"}, status_code=404)
        if status and status != a.status:
            a.events = (a.events or []) + [{"at": _dt.datetime.now(_dt.timezone.utc).isoformat(), "status": status,
                                            "text": "", "by": "you"}]
            a.status = status
            a.log = (a.log or []) + [f"status set to {status}"]
        if isinstance(body.get("notes"), str):
            a.notes = body["notes"][:20_000]
        s.commit()
        return {"job_id": job_id, "status": a.status, "notes": a.notes}


def _busy(job_id: int) -> bool:
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None or a.status not in ("filling", "submitting", "tailoring"):
            return False
        return bool(a.updated_at and _dt.datetime.now(_dt.timezone.utc) - a.updated_at < STALE_RUN)


def _bg(fn, *args):
    # The run records its own failure on the Application; a background task
    # has no client left to raise to.
    try:
        fn(*args)
    except Exception:
        pass


# Each run is a Chromium session plus an LLM call; a batch runs them one after
# another in a single background task rather than N browsers at once.
MAX_BATCH = 10


def _run_batch(job_ids: list[int], profile: str | None = None) -> None:
    from . import autofill

    for jid in job_ids:
        _bg(autofill.prepare, jid, None, profile)


@router.post("/autofill/batch")
def api_autofill_batch(body: dict, background: BackgroundTasks):
    """Autofill several jobs in sequence ("Apply to the top N"). Body:
    {"job_ids": [...]}. Follows the Settings submit mode like single runs."""
    from . import autofill

    ids = [int(i) for i in (body.get("job_ids") or []) if str(i).isdigit()][:MAX_BATCH]
    with session() as s:
        ids = [i for i in ids if s.get(Job, i) is not None]
    ids = [i for i in ids if not _busy(i)]
    if not ids:
        return JSONResponse({"error": "no runnable jobs in the batch"}, status_code=400)
    for i in ids:
        autofill._log(i, status="filling", msg="autofill queued (batch)")
    background.add_task(_run_batch, ids, body.get("profile"))
    return {"job_ids": ids, "status": "filling"}


@router.post("/autofill/{job_id}")
def api_autofill(job_id: int, background: BackgroundTasks, submit: bool | None = None, profile: str | None = None):
    """Start the autofill agent for one job. Runs in the background (a browser
    session plus tailoring can take minutes); poll GET /applications/{id}.
    `submit` overrides the Settings mode for this run."""
    from . import autofill

    with session() as s:
        if s.get(Job, job_id) is None:
            return JSONResponse({"error": f"no job {job_id}"}, status_code=404)
    if _busy(job_id):
        return JSONResponse({"error": "autofill is already running for this job"}, status_code=409)
    autofill._log(job_id, status="filling", msg="autofill queued")
    background.add_task(_bg, autofill.prepare, job_id, submit, profile)
    return {"job_id": job_id, "status": "filling"}


@router.post("/autofill/{job_id}/submit")
def api_autofill_submit(job_id: int, body: dict, background: BackgroundTasks):
    """Submit the reviewed form. Body: {"values": {field_key: value}}."""
    from . import autofill

    values = body.get("values")
    if not isinstance(values, dict):
        return JSONResponse({"error": "body must be {\"values\": {key: value}}"}, status_code=400)
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a is None or not a.form:
            return JSONResponse({"error": "run autofill before submitting"}, status_code=400)
    if _busy(job_id):
        return JSONResponse({"error": "autofill is already running for this job"}, status_code=409)
    clean = {str(k): (None if v is None else str(v)[:10_000]) for k, v in values.items()}
    autofill._log(job_id, status="submitting", msg="submit queued")
    background.add_task(_bg, autofill.submit_reviewed, job_id, clean)
    return {"job_id": job_id, "status": "submitting"}


def _fact_out(f: dict) -> dict:
    return {"id": f.get("id"), "text": f.get("text", ""), "metric": f.get("metric", ""), "tags": f.get("tags", [])}


def _profile_out(raw: dict, *, using_example: bool) -> dict:
    """Shape a raw profile dict (from profile.yaml/example or an import) into
    the GET /api/profile contract."""
    return {
        "using_example": using_example,
        "contact": raw.get("contact", {}),
        "application_answers": raw.get("application_answers", {}),
        "education": raw.get("education", []),
        "experience": [
            {
                "id": role.get("id"),
                "title": role.get("title", ""),
                "org": role.get("org", ""),
                "location": role.get("location", ""),
                "start": role.get("start", ""),
                "end": role.get("end", ""),
                "facts": [_fact_out(f) for f in role.get("facts", [])],
            }
            for role in raw.get("experience", [])
        ],
        "skills": raw.get("skills", {}),
        "other_facts": [_fact_out(f) for f in raw.get("other_facts", [])],
        "summary": raw.get("summary", ""),
        "projects": [
            {"id": p.get("id"), "name": p.get("name", ""), "url": p.get("url", ""), "start": p.get("start", ""),
             "end": p.get("end", ""), "facts": [_fact_out(f) for f in p.get("facts", []) or []]}
            for p in raw.get("projects", []) or []
        ],
        "certifications": raw.get("certifications", []) or [],
        "custom_sections": raw.get("custom_sections", []) or [],
    }


@router.post("/google/connect")
def google_connect(body: dict):
    """Start Google sign-in for Gmail. Returns the consent URL to open."""
    from . import gmail

    try:
        return {"url": gmail.start_auth(allow_send=bool(body.get("allow_send")))}
    except Exception as exc:
        return JSONResponse({"error": str(exc)[:800]}, status_code=400)


@router.get("/google/callback")
def google_callback(code: str | None = None, state: str | None = None, error: str | None = None):
    """Where Google sends the browser after consent. Lands back on the Inbox
    page either way, with the outcome in the query string."""
    from urllib.parse import quote

    from fastapi.responses import RedirectResponse

    from . import gmail, inbox

    if error or not code or not state:
        return RedirectResponse(f"/inbox?google_error={quote(error or 'sign-in was cancelled')}", status_code=303)
    try:
        address = gmail.finish_auth(code, state)
    except Exception as exc:
        return RedirectResponse(f"/inbox?google_error={quote(str(exc)[:200])}", status_code=303)
    # A different account (or a first connection) starts its own history.
    inbox._save_state(gmail_history_id=None, last_check_at=None, last_error=None)
    return RedirectResponse(f"/inbox?google=connected&address={quote(address)}", status_code=303)


@router.post("/google/disconnect")
def google_disconnect():
    from . import gmail

    gmail.disconnect()
    return {"ok": True}


@router.get("/settings")
def get_settings():
    """Current LLM provider/model and which providers have a key — never the
    keys themselves."""
    return settings_mod.masked()


@router.put("/settings")
def put_settings(body: dict):
    """Save the selected provider/model and any newly-entered API keys."""
    settings_mod.save(body)
    return settings_mod.masked()


def _rescore_bg(background: BackgroundTasks) -> None:
    from . import ingest

    background.add_task(_bg, ingest.rescore_all)


@router.get("/profile")
def get_profile(profile: str | None = None):
    """A resume profile + fact bank merged with the shared candidate data
    (default profile if none named; the annotated example before setup)."""
    prof = profile_mod.load(profile)
    out = _profile_out(prof.raw, using_example=profile_mod.using_example())
    out["meta"] = {"id": prof.id, "name": prof.name, "targets": prof.targets,
                   "targets_explicit": bool((prof.raw.get("meta") or {}).get("targets"))}
    out["preferences"] = prof.preferences
    out["apply_style"] = prof.apply_style
    return out


@router.put("/profile")
def put_profile(body: dict, background: BackgroundTasks, profile: str | None = None):
    """Save an edited profile: shared parts (contact, work authorization,
    preferences, apply style) to candidate.yaml, resume content to the profile's
    file. Re-scores the feed in the background, since skills may have changed."""
    pid = profile_mod.write(body, profile)
    _rescore_bg(background)
    return {"saved": True, "profile": pid}


def _store_original(profile: str | None, filename: str, data: bytes) -> None:
    pid = profile or profile_mod.default_id() or "default"
    ext = Path(filename).suffix.lower() if Path(filename).suffix.lower() in (".pdf", ".docx", ".doc") else ".pdf"
    for old in profile_mod.PROFILES_DIR.glob(f"{profile_mod.slugify(pid)}.original.*"):
        old.unlink(missing_ok=True)
    profile_mod.PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    (profile_mod.PROFILES_DIR / f"{profile_mod.slugify(pid)}.original{ext}").write_bytes(data)


def _original(profile: str | None) -> Path | None:
    pid = profile or profile_mod.default_id() or "default"
    return next(iter(profile_mod.PROFILES_DIR.glob(f"{profile_mod.slugify(pid)}.original.*")), None)


@router.get("/profile/style")
def get_style(profile: str | None = None):
    from . import resume

    p = profile_mod.load(profile)
    orig = _original(p.id)
    return {"style": resume.style_of(p), "themes": resume.THEMES, "fonts": resume.FONTS, "sections": resume.SECTIONS,
            "has_original": bool(orig), "original_name": orig.name if orig else None,
            "optimizing": (p.apply_style.get("resume_edits") or "honest") != "none"}


@router.put("/profile/style")
def put_style(body: dict, profile: str | None = None):
    from . import resume

    p = profile_mod.load(profile)
    st = {**resume.style_of(p), **{k: body[k] for k in ("theme", "font", "size", "alignment", "fit_one_page", "sections") if k in body}}
    profile_mod.update_style(p.id, st)
    return get_style(p.id)


@router.get("/profile/resume.pdf")
def profile_resume_pdf(profile: str | None = None):
    """The profile's own resume in its chosen style. Re-rendered only when the
    profile or its style changed since the last render."""
    import hashlib
    import json as _json

    from . import resume

    p = profile_mod.load(profile)
    key = hashlib.sha256(_json.dumps({"raw": p.raw, "style": resume.style_of(p)}, sort_keys=True, default=str).encode()).hexdigest()
    out = resume.OUT / f"profile-{p.id}"
    pdf, stamp = out / "resume.pdf", out / ".render-key"
    if not (pdf.exists() and stamp.exists() and stamp.read_text() == key):
        try:
            pdf = resume.render_base(p)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)[:400]}, status_code=500)
        stamp.write_text(key)
    name = f"{profile_mod.full_name(p.contact).replace(' ', '_') or 'resume'}_Resume.pdf"
    return FileResponse(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store",
                        "Content-Disposition": f'inline; filename="{name}"'})


@router.get("/profile/original")
def profile_original(profile: str | None = None):
    path = _original(profile)
    if not path:
        return JSONResponse({"error": "no original upload kept for this profile"}, status_code=404)
    mt = "application/pdf" if path.suffix == ".pdf" else "application/octet-stream"
    return FileResponse(path, media_type=mt, filename=f"original{path.suffix}")


@router.post("/cover_letter/preview")
def cover_letter_preview(body: dict, profile: str | None = None):
    """A sample cover letter for one job (default: the best match), with the
    current instructions and sample, so the user can judge the voice before
    letters go out on applications. Nothing is saved."""
    from . import coverletter

    pid = profile or profile_mod.default_id()
    with session() as s:
        if body.get("job_id"):
            j = s.get(Job, int(body["job_id"]))
        else:
            rel = func.coalesce(Job.scores[pid].as_float(), Job.relevance) if pid else Job.relevance
            j = (s.query(Job).join(Employer).filter(eligibility.eligible(), job_is_open(), Job.description.isnot(None))
                 .order_by(rel.desc()).first())
        if j is None:
            return JSONResponse({"error": "no job to preview against"}, status_code=404)
        title, company, desc, jid = j.title, j.employer.name, j.description, j.id
    prof = profile_mod.load(pid)
    try:
        body_text = coverletter.generate(prof, title, company, desc)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)
    return {"job_id": jid, "title": title, "company": company, "letter": coverletter.compose(prof, body_text, company)}


@router.get("/memories")
def get_memories():
    from . import memories

    return {"items": memories.load(), "scopes": memories.SCOPES}


@router.post("/memories")
def add_memory(body: dict):
    from . import memories

    try:
        return memories.add(body.get("text", ""), body.get("scope", ""))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.put("/memories/{mid}")
def edit_memory(mid: str, body: dict):
    from . import memories

    try:
        return memories.update(mid, body.get("text"), body.get("scope"))
    except KeyError:
        return JSONResponse({"error": "not found"}, status_code=404)


@router.delete("/memories/{mid}")
def forget_memory(mid: str):
    from . import memories

    memories.forget(mid)
    return {"forgotten": mid}


@router.get("/answers")
def get_answers():
    """The answer bank: questions the user answered in review, reused on the
    next form that asks the same thing."""
    from . import autofill

    return list(reversed(autofill.bank_load()))


@router.put("/answers")
def edit_answer(body: dict):
    from . import autofill

    q, a = (body.get("question") or "").strip(), (body.get("answer") or "").strip()
    if not q or not a:
        return JSONResponse({"error": "question and answer are required"}, status_code=400)
    autofill.bank_remember([(q, a)])
    return {"saved": True}


@router.delete("/answers")
def forget_answer(question: str):
    from . import autofill

    autofill.bank_forget(question)
    return {"forgotten": question}


@router.get("/documents")
def get_documents():
    from . import documents

    return {"items": documents.load(), "categories": documents.CATEGORIES, "usage": documents.usage()}


@router.post("/documents")
async def upload_document(request: Request):
    from . import documents

    form = await request.form()
    f = form.get("file")
    if f is None or not hasattr(f, "read"):
        return JSONResponse({"error": "missing multipart field 'file'"}, status_code=400)
    data = await f.read()
    try:
        return documents.add(f.filename or "document", data, str(form.get("category") or ""))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@router.get("/documents/{did}")
def download_document(did: str):
    from . import documents

    p = documents.path(did)
    if not p:
        return JSONResponse({"error": "not found"}, status_code=404)
    name = next((i["name"] for i in documents.load() if i["id"] == did), p.name)
    return FileResponse(p, filename=name)


@router.delete("/documents/{did}")
def delete_document(did: str):
    from . import documents

    documents.remove(did)
    return documents.usage()


@router.get("/profiles")
def get_profiles():
    return profile_mod.list_profiles()


@router.post("/profiles")
def post_profile(body: dict, background: BackgroundTasks):
    """New resume profile, copied from `copy_from` (default: the default
    profile) and aimed at `targets` (job titles)."""
    name = (body.get("name") or "").strip()
    if not name:
        return JSONResponse({"error": "name is required"}, status_code=400)
    pid = profile_mod.create_profile(name, body.get("copy_from"), body.get("targets") or [])
    _rescore_bg(background)
    return {"id": pid, "profiles": profile_mod.list_profiles()}


@router.put("/profiles/{pid}")
def put_profile_meta(pid: str, body: dict, background: BackgroundTasks):
    if pid not in {p["id"] for p in profile_mod.list_profiles()}:
        return JSONResponse({"error": f"no profile {pid}"}, status_code=404)
    profile_mod.update_meta(pid, body.get("name"), body.get("targets"))
    if body.get("default"):
        profile_mod.set_default(pid)
    _rescore_bg(background)
    return profile_mod.list_profiles()


@router.delete("/profiles/{pid}")
def delete_profile(pid: str, background: BackgroundTasks):
    try:
        profile_mod.delete_profile(pid)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    _rescore_bg(background)
    return profile_mod.list_profiles()


@router.post("/profile/import")
async def import_profile(request: Request):
    """Extract an uploaded resume (PDF/DOCX, multipart field `file`) or raw
    text (JSON `{"text": ...}`) into the profile shape. Does NOT save — the
    user reviews/edits in the profile editor and PUTs to persist."""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            return JSONResponse({"error": "missing multipart field 'file'"}, status_code=400)
        raw = await upload.read()
        original = (upload.filename or "resume", raw)
        if len(raw) > MAX_UPLOAD_BYTES:
            return JSONResponse(
                {"error": f"file too large (max {MAX_UPLOAD_BYTES // (1024 * 1024)} MB)"},
                status_code=413,
            )
        try:
            text = resume_import.extract_text(upload.filename or "", raw)
        except Exception:
            # Corrupt, encrypted, or non-resume file — a bad upload shouldn't 500.
            return JSONResponse(
                {"error": "couldn't read that file — is it a valid PDF or DOCX?"},
                status_code=400,
            )
    else:
        body = await request.json()
        text = body.get("text", "")

    if not text.strip():
        return JSONResponse({"error": "no text could be extracted from the upload"}, status_code=400)

    try:
        out = resume_import.import_resume(text)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)
    if content_type.startswith("multipart/form-data"):
        # Keep the file as uploaded, for the Resume tab's "Original upload".
        _store_original(request.query_params.get("profile"), *original)
    return out


@router.post("/facts/draft")
def facts_draft(body: dict):
    """Draft strong resume bullets from the user's rough notes for one role
    (or freestanding, if `role` is omitted)."""
    notes = body.get("notes", "")
    role = body.get("role")
    try:
        return factgen.draft_facts(notes, role)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=503)


@router.post("/tailor")
def api_tailor(body: dict):
    """Tailor a resume against a pasted job description, with no Job row.

    For postings we don't crawl — a referral, a LinkedIn listing, an employer
    whose ATS has no connector yet. Same fact-bank constraint applies, so the
    result is as truthful as the one-click path.
    """
    from . import apply as apply_mod

    description = (body.get("description") or "").strip()
    if not description:
        return JSONResponse({"error": "Paste a job description first."}, status_code=400)
    if len(description) > MAX_JD_CHARS:
        return JSONResponse(
            {"error": f"Job description is too long ({len(description)} chars, max {MAX_JD_CHARS})."},
            status_code=400,
        )

    # Grounded is the safe default; "invent" is opt-in and flags every bullet it
    # can't back as unverified.
    mode = "invent" if (body.get("mode") == "invent") else "grounded"

    try:
        return apply_mod.tailor_for_description(
            title=(body.get("title") or "").strip() or "Untitled role",
            description=description,
            ats=((body.get("ats") or "").strip().lower() or None),
            company=(body.get("company") or "").strip() or None,
            mode=mode,
        )
    except Exception as exc:
        # Same mapping as one-click apply: a provider/key failure is a 503, not
        # an uncaught 500 the dashboard can only show as "unreachable".
        status = 503 if isinstance(exc, RuntimeError) else 500
        return JSONResponse({"error": str(exc)}, status_code=status)


@router.post("/apply/{job_id}")
def api_apply(job_id: int, profile: str | None = None):
    """Tailor + render a resume for one job and record the application."""
    from . import apply as apply_mod

    request_profile = profile

    try:
        res = apply_mod.apply_to_job(job_id, request_profile)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)
    except Exception as exc:
        # Mirror web.py's one-click-apply: a failed tailor/render shouldn't
        # leave the Application stuck mid-"tailoring" with no explanation.
        with session() as s:
            a = s.query(Application).filter_by(job_id=job_id).one_or_none()
            if a:
                a.status = "error"
                a.log = (a.log or []) + [f"apply failed: {str(exc)[:200]}"]
                s.commit()
        status = 503 if isinstance(exc, RuntimeError) else 500
        return JSONResponse({"error": str(exc)}, status_code=status)

    return {
        "job_id": res["job_id"],
        "apply_url": res["apply_url"],
        "resume_url": res["resume_url"],
        "headline": res["headline"],
        "summary": res["summary"],
        "bullets": res["bullet_list"],
        "skills_ordered": res["skills_ordered"],
        "ats": res["ats"],
        "ats_match": res["ats_match"],
        "warnings": res["warnings"],
        "using_example_profile": res["using_example_profile"],
    }
