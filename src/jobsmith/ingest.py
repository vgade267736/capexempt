from __future__ import annotations

from . import connectors
from . import profile as profile_mod
from .db import Employer, Job, session, utcnow
from .match import Matcher, describe_any, matchers, prescreen_any
from .postdate import parse_posted
from .relevance import disqualify, work_auth_signals


def apply_scores(job: Job, ms: list[Matcher], default_id: str | None) -> None:
    """Score a job for every profile; `relevance` mirrors the default one."""
    scores, reasons = {}, {}
    for m in ms:
        scores[m.profile_id], reasons[m.profile_id] = m.score(job.title, job.description)
    job.scores = scores
    pick = default_id if default_id in scores else next(iter(scores))
    job.relevance, job.relevance_reasons = scores[pick], reasons[pick]


# A complete crawl that would close more than this share of a board's open
# postings is held, not trusted: an API returning 0 or a half page is far
# likelier than a third of a company's jobs vanishing overnight.
MASS_CLOSE = 0.30


def ingest_employer(emp: Employer, s, limit: int | None = None, ms: list[Matcher] | None = None) -> tuple[int, int]:
    """Fetch and upsert one employer's postings. Returns (new, updated)."""
    ms = ms or matchers()
    default_id = profile_mod.default_id()
    conn = connectors.get(emp.ats)
    if conn is None or not emp.ats_config:
        return (0, 0)

    config, emp_id = dict(emp.ats_config), emp.id
    crawl_started = utcnow()
    # Every stored posting of this employer in one query (not one per
    # posting). Those with a description are "known": connectors that fetch a
    # description per posting skip them, so a re-crawl costs the listing plus
    # one request per *new* posting.
    existing = {j.external_id: j for j in s.query(Job).filter(Job.employer_id == emp_id)}
    known = {x for x, j in existing.items() if j.description is not None}
    # End the read transaction before the network fetch, which can take
    # minutes: an open transaction holds locks that block schema changes, and
    # everything else then queues behind those.
    s.commit()
    raw = conn.fetch(config, limit=limit, prescreen=prescreen_any(ms), known=known, describe=describe_any(ms))
    new = updated = 0
    seen: set[str] = set()

    for r in raw:
        # Column widths are enforced here, once, for every connector: one
        # Greenhouse posting listing dozens of cities in `location` used to
        # fail the whole employer's batch.
        r.external_id = r.external_id[:200]
        r.title = (r.title or "")[:400]
        r.location = r.location[:300] if r.location else r.location
        r.posted_on = str(r.posted_on)[:80] if r.posted_on else r.posted_on
        seen.add(r.external_id)
        job = existing.get(r.external_id)
        if job is not None and (r.extra.get("known") or (r.extra.get("listing_only") and job.description is None)):
            # Nothing new to read: keep the stored description (or the lack
            # of one, until the background pass fetches it). Refresh what the
            # listing carries, and re-score only if the title moved.
            job.last_seen = utcnow()
            if r.title and r.title != job.title:
                job.title = r.title
                apply_scores(job, ms, default_id)
                updated += 1
            if r.location and not job.location:
                job.location = r.location
            continue
        if job is None:
            job = Job(employer_id=emp_id, external_id=r.external_id, first_seen=utcnow())
            s.add(job)
            existing[r.external_id] = job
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
        job.signals = work_auth_signals(r.description)
        apply_scores(job, ms, default_id)

    e = s.get(Employer, emp_id)
    if e is not None and limit is None:
        # Only a complete crawl says what's still listed. A `limit`ed run, a
        # listing the server capped, or one that would close a big share of
        # the board at once leaves the stamps alone, so nothing is hidden on
        # its evidence.
        from .api import _outside_us

        was_open = [x for x, j in existing.items() if e.prev_crawled_at is None or (j.last_seen and j.last_seen >= e.prev_crawled_at)]
        # Postings abroad drop out of the listing on purpose (Workday's
        # server-side US filter), so they don't count toward the mass-close
        # check; they still close normally after two complete crawls.
        missing = [x for x in was_open if x not in seen and not _outside_us(existing[x].location)]
        if getattr(raw, "truncated", False):
            e.crawl_note = f"truncated: {raw.note}"
        elif len(was_open) >= 10 and len(missing) > MASS_CLOSE * len(was_open):
            e.crawl_note = f"held: {len(missing)} of {len(was_open)} open postings missing at once; rechecking next crawl"
        else:
            e.prev_crawled_at, e.last_crawled_at = e.last_crawled_at, crawl_started
            e.crawl_note = getattr(raw, "note", "") or None
    s.commit()
    return (new, updated)


def _claim(s, ids: list[int] | None, ats: set[str] | None, done: list[int]) -> int | None:
    """Claim the next due employer for this worker: FOR UPDATE SKIP LOCKED,
    so concurrent workers (and a CLI crawl beside autopilot) never take the
    same one. `done` holds this run's attempts: each employer is tried once
    per run (a failed one used to be released and re-claimed in a loop, 85
    hits on bot-checked tenants in seconds). A tenant behind a bot check is
    left alone for 24 hours; any other claim older than 2 hours is treated
    as abandoned."""
    from sqlalchemy import text

    where = ["ats_verified_at IS NOT NULL",
             "(crawl_claimed_at IS NULL OR crawl_claimed_at < now() - interval '2 hours')",
             "NOT (coalesce(crawl_note, '') LIKE 'bot check%%' AND crawl_claimed_at > now() - interval '24 hours')",
             "NOT (id = ANY(:done))"]
    params: dict = {"done": done or [0]}
    if ids is not None:
        where.append("id = ANY(:ids)")
        params["ids"] = ids
    if ats:
        where.append("ats = ANY(:ats)")
        params["ats"] = list(ats)
    row = s.execute(text(
        "UPDATE employers SET crawl_claimed_at = now() WHERE id = ("
        f" SELECT id FROM employers WHERE {' AND '.join(where)}"
        " ORDER BY last_crawled_at NULLS FIRST, lca_count DESC NULLS LAST"
        " FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING id"), params).first()
    s.commit()
    return row[0] if row else None


def _note(s, emp_id: int, note: str) -> None:
    from sqlalchemy import text

    s.execute(text("UPDATE employers SET crawl_note = :n, crawl_claimed_at = now() WHERE id = :i"),
              {"n": note[:300], "i": emp_id})
    s.commit()


def _release(s, emp_id: int) -> None:
    from sqlalchemy import text

    s.execute(text("UPDATE employers SET crawl_claimed_at = NULL WHERE id = :i"), {"i": emp_id})
    s.commit()


# Connectors that drive a headless browser: one at a time (memory).
BROWSER_ATS = {"cornerstone", "browser"}


def crawl(ids: list[int] | None = None, ats: set[str] | None = None, workers: int = 6,
          limit: int | None = None, on_result=None) -> list[tuple]:
    """Crawl employers in parallel: `workers` threads, each holding one
    employer at a time (so one request in flight per tenant), all Workday
    traffic sharing ratelimit.WORKDAY. Returns (slug, new, updated, error)."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from .ratelimit import Throttled

    from .connectors.workday import BotChallenge

    ms = matchers()
    browser_lock = threading.Lock()
    results: list[tuple] = []
    lock = threading.Lock()
    done: list[int] = []

    def worker():
        with session() as s:
            while True:
                with lock:
                    eid = _claim(s, ids, ats, list(done))
                    if eid is not None:
                        done.append(eid)
                if eid is None:
                    return
                emp = s.get(Employer, eid)
                slug = emp.slug
                try:
                    if emp.ats in BROWSER_ATS:
                        with browser_lock:
                            new, upd = ingest_employer(emp, s, limit=limit, ms=ms)
                    else:
                        new, upd = ingest_employer(emp, s, limit=limit, ms=ms)
                    res = (slug, new, upd, None)
                except BotChallenge as exc:
                    # Keep the claim stamp: with this note it holds the tenant
                    # off for 24 hours instead of being retried.
                    s.rollback()
                    _note(s, eid, f"bot check: {exc}")
                    res = (slug, 0, 0, f"bot check, skipped for 24h: {exc}")
                    eid = None
                except Throttled as exc:
                    s.rollback()
                    res = (slug, 0, 0, f"throttled, next cycle: {exc}")
                except Exception as exc:  # one bad tenant shouldn't kill the crawl
                    s.rollback()
                    res = (slug, 0, 0, f"{type(exc).__name__}: {str(exc)[:100]}")
                finally:
                    if eid is not None:
                        _release(s, eid)
                with lock:
                    results.append(res)
                if on_result:
                    on_result(res)

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for _ in range(max(1, workers)):
            pool.submit(worker)
    return results


def ingest_all(only: str | None = None, limit: int | None = None, workers: int = 6, on_result=None):
    """Crawl every employer with a verified ATS endpoint (or just `only`)."""
    ids = None
    if only:
        with session() as s:
            ids = [e.id for e in s.query(Employer).filter(Employer.slug == only)]
    return crawl(ids=ids, workers=workers, limit=limit, on_result=on_result)


def describe_pending(limit: int = 100, ms: list[Matcher] | None = None) -> dict:
    """The slow background pass: fetch descriptions for listing-only postings
    (unclear titles), best title score first, then disqualify and re-score
    them. Returns counts."""
    from sqlalchemy import or_

    from .api import _outside_us

    ms = ms or matchers()
    default_id = profile_mod.default_id()
    done = failed = 0
    # Only platforms that can fetch one posting, never a tenant held for a
    # bot check, and US postings only (the feed hides the rest).
    able = [a for a, c in connectors.REGISTRY.items() if hasattr(c, "fetch_one")]
    with session() as s:
        rows = (s.query(Job).join(Employer)
                .filter(Job.description.is_(None), Job.hidden.isnot(True), Employer.ats_verified_at.isnot(None),
                        Employer.ats.in_(able),
                        or_(Employer.crawl_note.is_(None), ~Employer.crawl_note.like("bot check%")))
                .order_by(Job.relevance.desc().nullslast(), Job.first_seen.desc()).limit(limit * 3).all())
        rows = [j for j in rows if not _outside_us(j.location)][:limit]
        blocked: set[int] = set()
        for job in rows:
            if job.employer_id in blocked:
                continue
            got = fill_description(job, s, ms, default_id)
            if got == "blocked":
                blocked.add(job.employer_id)
                failed += 1
            elif got:
                done += 1
            else:
                failed += 1
        s.commit()
    return {"described": done, "failed": failed}


def fill_description(job: Job, s, ms: list[Matcher] | None = None, default_id: str | None = None) -> bool:
    """Fetch one posting's description on demand (connectors with
    `fetch_one`), then run the disqualifier and re-score it."""
    from .connectors.workday import BotChallenge

    conn = connectors.get(job.employer.ats)
    fetch_one = getattr(conn, "fetch_one", None)
    if fetch_one is None:
        return False
    try:
        r = fetch_one(dict(job.employer.ats_config or {}), job.url, job.external_id)
    except BotChallenge as exc:
        # Hold the tenant off for 24 hours, as a crawl would.
        _note(s, job.employer_id, f"bot check: {exc}")
        return "blocked"
    except Exception:
        return False
    if not r or not r.description:
        return False
    job.description = r.description
    job.location = r.location or job.location
    job.remote = r.remote or job.remote
    job.disqualified = disqualify(r.description)
    job.signals = work_auth_signals(r.description)
    apply_scores(job, ms or matchers(), default_id or profile_mod.default_id())
    return True


def rescore_all(batch: int = 500) -> int:
    """Re-score every stored posting against the current profiles (after a
    profile's targets or skills change) and re-read its stated restrictions.
    Pure CPU, no network."""
    ms, default_id = matchers(), profile_mod.default_id()
    n = 0
    with session() as s:
        ids = [i for (i,) in s.query(Job.id).order_by(Job.id)]
        for start in range(0, len(ids), batch):
            for job in s.query(Job).filter(Job.id.in_(ids[start:start + batch])):
                apply_scores(job, ms, default_id)
                # Restrictions are re-read too, so a change to the rules in
                # relevance.DISQUALIFIERS reaches postings already stored.
                if job.description:
                    job.disqualified = disqualify(job.description)
                    job.signals = work_auth_signals(job.description)
                n += 1
            s.commit()
    return n
