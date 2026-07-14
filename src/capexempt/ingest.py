from __future__ import annotations

from . import connectors
from .db import Employer, Job, session, utcnow
from .postdate import parse_posted
from .relevance import disqualify, score, title_prescreen


def ingest_employer(emp: Employer, s, limit: int | None = None) -> tuple[int, int]:
    """Fetch and upsert one employer's postings. Returns (new, updated)."""
    conn = connectors.get(emp.ats)
    if conn is None or not emp.ats_config:
        return (0, 0)

    raw = conn.fetch(emp.ats_config, limit=limit, prescreen=title_prescreen)
    new = updated = 0

    for r in raw:
        job = s.query(Job).filter_by(employer_id=emp.id, external_id=r.external_id).one_or_none()
        if job is None:
            job = Job(employer_id=emp.id, external_id=r.external_id, first_seen=utcnow())
            s.add(job)
            new += 1
        elif job.content_hash == r.content_hash:
            job.last_seen = utcnow()   # unchanged — skip rescoring
            continue
        else:
            updated += 1

        job.title = r.title
        job.url = r.url
        job.location = r.location
        job.description = r.description
        job.posted_on = r.posted_on
        job.posted_at = parse_posted(r.posted_on, job.first_seen or utcnow())
        job.remote = r.remote
        job.content_hash = r.content_hash
        job.last_seen = utcnow()

        job.disqualified = disqualify(r.description)
        job.relevance, job.relevance_reasons = score(r.title, r.description)

    s.commit()
    return (new, updated)


def ingest_all(only: str | None = None, limit: int | None = None):
    """Crawl every employer with a verified ATS endpoint."""
    results = []
    with session() as s:
        q = s.query(Employer).filter(Employer.ats_verified_at.isnot(None))
        if only:
            q = q.filter(Employer.slug == only)
        for emp in q.all():
            try:
                new, upd = ingest_employer(emp, s, limit=limit)
                results.append((emp.slug, new, upd, None))
            except Exception as exc:  # one bad tenant shouldn't kill the crawl
                s.rollback()
                results.append((emp.slug, 0, 0, str(exc)[:80]))
    return results
