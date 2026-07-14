"""JSON API for the Next.js dashboard.

Kept separate from web.py (the server-rendered pages) so the dashboard has a
clean data contract. Mounted under /api by web.py.
"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import case, func

from .db import Application, Employer, Job, session

router = APIRouter(prefix="/api")

CATEGORIES = ["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research", "unknown"]


@router.get("/overview")
def overview():
    with session() as s:
        employers = s.query(Employer).count()
        crawlable = s.query(Employer).filter(Employer.ats_verified_at.isnot(None)).count()
        jobs = s.query(Job).count()
        disqualified = s.query(Job).filter(Job.disqualified.isnot(None)).count()
        surfaced = s.query(Job).filter(Job.disqualified.is_(None), Job.relevance >= 0.35).count()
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
            {"ats": ats, "count": count,
             "verified": s.query(Employer).filter(Employer.ats == ats, Employer.ats_verified_at.isnot(None)).count()}
            for ats, count in s.query(Employer.ats, func.count())
                .filter(Employer.ats.isnot(None))
                .group_by(Employer.ats).order_by(func.count().desc()).all()
        ]

        # Relevance histogram over surfaced jobs.
        buckets = [(0.35, 0.5), (0.5, 0.65), (0.65, 0.8), (0.8, 0.9), (0.9, 1.01)]
        relevance = []
        for lo, hi in buckets:
            c = s.query(Job).filter(Job.disqualified.is_(None), Job.relevance >= lo, Job.relevance < hi).count()
            relevance.append({"bucket": f"{lo:.2f}", "lo": lo, "hi": hi, "count": c})

        app_status = [
            {"status": st, "count": c}
            for st, c in s.query(Application.status, func.count()).group_by(Application.status).all()
        ]

        # Top employers by surfaced (relevant, non-disqualified) job count.
        top = (
            s.query(Employer, func.count(Job.id).label("n"))
            .join(Job)
            .filter(Job.disqualified.is_(None), Job.relevance >= 0.35)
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


@router.get("/jobs")
def jobs(q: str = "", min_score: float = 0.35, category: str = "", remote: bool = False,
         include_risky: bool = False, sort: str = "relevance", limit: int = 100):
    with session() as s:
        query = (
            s.query(Job).join(Employer)
            .filter(Job.disqualified.is_(None), Job.relevance >= min_score)
        )
        if q:
            query = query.filter(Job.title.ilike(f"%{q}%"))
        if category:
            query = query.filter(Employer.exempt_category == category)
        if remote:
            query = query.filter(Job.remote.is_(True))
        if not include_risky:
            query = query.filter(Employer.citizenship_risk.is_(False))

        if sort == "recent":
            # Newest first. posted_at is approximate for Workday relative dates;
            # rows without a parseable date sort last, then by relevance.
            order = (Job.posted_at.desc().nullslast(), Job.relevance.desc())
        else:
            order = (Job.relevance.desc(), Job.posted_at.desc().nullslast())
        rows = query.order_by(*order).limit(limit).all()

        applied = {a.job_id for a in s.query(Application).all()}
        return [
            {
                "id": j.id, "title": j.title, "employer": j.employer.name,
                "employer_slug": j.employer.slug, "category": j.employer.exempt_category,
                "location": j.location, "remote": j.remote, "relevance": round(j.relevance or 0, 2),
                "posted_on": j.posted_on, "url": j.url, "ats": j.employer.ats,
                "clearance": j.employer.citizenship_risk, "lca": j.employer.lca_count,
                "queued": j.id in applied,
            }
            for j in rows
        ]


@router.get("/employers")
def employers(only_verified: bool = False, limit: int = 300):
    with session() as s:
        query = (
            s.query(Employer, func.count(Job.id).label("n"))
            .outerjoin(Job).group_by(Employer.id)
        )
        if only_verified:
            query = query.filter(Employer.ats_verified_at.isnot(None))
        rows = query.order_by(Employer.lca_count.desc().nullslast()).limit(limit).all()
        return [
            {
                "slug": e.slug, "name": e.name, "category": e.exempt_category,
                "state": e.state, "city": e.city, "lca": e.lca_count,
                "median_wage": e.lca_median_wage, "ats": e.ats,
                "verified": e.ats_verified_at is not None, "clearance": e.citizenship_risk,
                "confidence": e.exempt_confidence, "jobs": n,
            }
            for e, n in rows
        ]


@router.get("/applications")
def applications():
    with session() as s:
        apps = s.query(Application).order_by(Application.created_at.desc()).all()
        return [
            {
                "job_id": a.job_id, "title": a.job.title, "employer": a.job.employer.name,
                "status": a.status, "url": a.job.url, "has_resume": bool(a.resume_path),
                "updated_at": a.updated_at.isoformat() if a.updated_at else None,
                "log": a.log or [],
            }
            for a in apps
        ]
