"""Autopilot: keep finding and applying while the user is away.

Each cycle:
  1. sync the application inbox (tracker updates, confirmations)
  2. re-crawl boards that are due: single-request boards (Greenhouse, Lever,
     Ashby) every cycle, slow paginated ones (Workday and the rest) once a day
  3. autofill the best new matches for the chosen profile, above the minimum
     match and within the daily cap, following the Settings submit mode

It runs as one daemon thread inside the API process (`start()`), waking each
minute to check whether a cycle is due and still enabled, so the Settings
toggle takes effect without restarting anything. `jobsmith autopilot --once`
runs a single cycle by hand.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback
from pathlib import Path

from sqlalchemy import func

from . import profile as profile_mod
from . import eligibility
from . import settings as settings_mod
from .db import Application, Employer, Job, job_is_open, session, utcnow

STATE = Path(__file__).resolve().parents[2] / "data" / "autopilot.local.json"
FAST_ATS = {"greenhouse", "lever", "ashby", "smartrecruiters"}
SLOW_RECRAWL = dt.timedelta(hours=24)
# How far back a posting still counts as "new" for auto-applying.
FRESH = dt.timedelta(days=3)
# Account-gated platforms are only auto-applied when account creation is set up.
ACCOUNT_ATS = {"workday"}

_lock = threading.Lock()
_thread: threading.Thread | None = None


def _state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def _save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=2, default=str))


def applied_today() -> int:
    start = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    with session() as s:
        return s.query(func.count(Application.id)).filter(
            Application.source == "autopilot", Application.created_at >= start
        ).scalar() or 0


# Workday lists newest first, so the first two pages catch new postings
# between the daily full crawls at the cost of 2 requests per tenant.
FRESH_PAGES = 2
DESCRIBE_PER_CYCLE = 50


def _crawl_due(log: list[str]) -> int:
    from .ingest import crawl, describe_pending

    now = utcnow()
    with session() as s:
        emps = s.query(Employer).filter(Employer.ats_verified_at.isnot(None)).all()
        full = [e.id for e in emps
                if e.ats in FAST_ATS or e.last_crawled_at is None or now - e.last_crawled_at >= SLOW_RECRAWL]
        fresh = [e.id for e in emps if e.ats == "workday" and e.id not in set(full)]
    res = crawl(ids=full, workers=6)
    new_total = sum(r[1] for r in res)
    errors = [r for r in res if r[3]]
    log.append(f"crawled {len(full)} boards, {new_total} new postings, {len(errors)} errors")
    if fresh:
        res = crawl(ids=fresh, workers=6, limit=FRESH_PAGES * 20)
        log.append(f"checked the newest postings on {len(fresh)} Workday boards: {sum(r[1] for r in res)} new")
    d = describe_pending(DESCRIBE_PER_CYCLE)
    log.append(f"described {d['described']} listing-only postings ({d['failed']} unavailable)")
    return new_total


def candidates(cfg: dict, limit: int) -> list[int]:
    from .api import _outside_us  # the feed's US-only rule

    pid = cfg.get("profile") or profile_mod.default_id()
    can_accounts = bool(settings_mod.load().get("ats_password")) and bool(settings_mod.application_email())
    since = utcnow() - FRESH
    with session() as s:
        taken = {a.job_id for a in s.query(Application.job_id)}
        rel = func.coalesce(Job.scores[pid].as_float(), Job.relevance) if pid else Job.relevance
        q = (
            s.query(Job, rel.label("m")).join(Employer)
            # Never autofill a posting whose description hasn't been read: the
            # sponsorship disqualifier runs on the description.
            .filter(eligibility.eligible(), Job.hidden.isnot(True), Job.description.isnot(None),
                    rel >= float(cfg.get("min_match", 0.7)),
                    Job.first_seen >= since, Employer.citizenship_risk.is_(False), job_is_open())
        )
        # In SQL, not after the fact: the strongest matches are often all
        # Workday, and filtering them out of an over-fetched page left nothing.
        if not can_accounts:
            q = q.filter(Employer.ats.notin_(ACCOUNT_ATS))
        rows = q.order_by(rel.desc(), Job.first_seen.desc()).limit(limit * 10 + len(taken)).all()
        out, per_employer = [], {}
        for j, _ in rows:
            if j.id in taken or _outside_us(j.location):
                continue
            # At most two per employer per cycle: twenty applications to one
            # company in an hour reads as spam to its recruiters.
            if per_employer.get(j.employer_id, 0) >= 2:
                continue
            per_employer[j.employer_id] = per_employer.get(j.employer_id, 0) + 1
            out.append(j.id)
            if len(out) >= limit:
                break
        return out


def run_cycle(force: bool = False) -> dict:
    """One autopilot pass. Returns a summary (also kept as the last run)."""
    from . import autofill, inbox

    if not _lock.acquire(blocking=False):
        return {"skipped": "a cycle is already running"}
    cfg = settings_mod.autopilot_settings()
    log: list[str] = []
    summary: dict = {"started": utcnow().isoformat(), "applied": [], "log": log}
    try:
        if not (cfg["enabled"] or force):
            summary["skipped"] = "autopilot is off"
            return summary
        if settings_mod.application_email() and (settings_mod.load().get("inbox") or {}).get("password"):
            try:
                r = inbox.sync()
                log.append(f"inbox: {r['new']} new emails, {len(r['updated'])} tracker updates")
            except Exception as exc:
                log.append(f"inbox sync failed: {str(exc)[:120]}")
        _crawl_due(log)
        room = max(0, int(cfg["daily_cap"]) - applied_today())
        if room == 0:
            log.append(f"daily cap of {cfg['daily_cap']} reached")
        for job_id in candidates(cfg, room):
            autofill._log(job_id, status="filling", source="autopilot", msg="autopilot picked this job")
            try:
                res = autofill.prepare(job_id, None, cfg.get("profile"))
                summary["applied"].append({"job_id": job_id, "status": res["status"]})
            except Exception as exc:
                summary["applied"].append({"job_id": job_id, "status": "error", "error": str(exc)[:120]})
        log.append(f"autofilled {len(summary['applied'])} jobs")
    except Exception as exc:
        log.append(f"cycle failed: {type(exc).__name__}: {str(exc)[:160]}")
        log.append(traceback.format_exc(limit=2)[-300:])
    finally:
        summary["finished"] = utcnow().isoformat()
        st = _state()
        st["last_run"] = summary
        if not summary.get("skipped"):
            st["last_cycle_at"] = summary["finished"]
        _save_state(st)
        _lock.release()
    return summary


def status() -> dict:
    cfg = settings_mod.autopilot_settings()
    st = _state()
    last = st.get("last_cycle_at")
    nxt = None
    if cfg["enabled"]:
        base = dt.datetime.fromisoformat(last) if last else utcnow()
        nxt = (base + dt.timedelta(minutes=int(cfg["interval_minutes"]))).isoformat() if last else utcnow().isoformat()
    return {**cfg, "running": _lock.locked(), "applied_today": applied_today(), "last_run": st.get("last_run"),
            "next_run": nxt, "thread_alive": bool(_thread and _thread.is_alive())}


def _loop() -> None:
    while True:
        try:
            cfg = settings_mod.autopilot_settings()
            if cfg["enabled"]:
                last = _state().get("last_cycle_at")
                due = last is None or utcnow() - dt.datetime.fromisoformat(last) >= dt.timedelta(minutes=int(cfg["interval_minutes"]))
                if due:
                    run_cycle()
        except Exception:
            pass
        time.sleep(60)


def start() -> None:
    """Start the background loop once per process."""
    global _thread
    if _thread and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="autopilot", daemon=True)
    _thread.start()
