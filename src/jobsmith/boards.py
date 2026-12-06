"""Find Greenhouse / Lever / Ashby boards for employers by guessing board tokens.

The general sponsor list is dominated by companies, not universities, and
companies overwhelmingly post on one of these three platforms. Each keys its
public API on a short token that is almost always the company's domain root or
name ("stripe", "palantir"), so a handful of cheap HTTP probes per employer
finds most boards without a browser.

A live board under a guessed token is NOT proof it's this employer's board
(see the `ms` story in the README), so every hit is identity-checked: the
board's own display name — Greenhouse's board API `name`, or the `<title>` of a
Lever/Ashby board page — must match the employer's name on whole words.
Prefix-of-string matching isn't enough: "Meta" must not claim "Metabolon".
"""

from __future__ import annotations

import datetime as dt
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
from sqlalchemy import or_

from . import connectors
from .db import Employer, session

UA = {"User-Agent": "jobsmith/0.1"}
_LEGAL = re.compile(
    r"\b(the|inc|incorporated|llc|l\.l\.c|llp|lp|ltd|limited|corp|corporation|co|company|plc|pbc|gmbh|"
    r"holdings|services|usa|us|america|americas)\b\.?",
    re.I,
)
_BOARD_NOISE = re.compile(r"\b(jobs|careers|career|job board|openings|current openings|at|work)\b", re.I)
_TITLE = re.compile(r"<title>([^<]*)</title>", re.I)


def _words(name: str) -> list[str]:
    n = _LEGAL.sub(" ", (name or "").lower().replace("&", " and "))
    return re.findall(r"[a-z0-9]+", n)


def names_match(board_name: str, employer_name: str, partial: bool = True) -> bool:
    """Whole-word match after stripping legal suffixes and board noise:
    'GitLab' ~ 'GitLab Inc.'. With `partial`, one name may be a word-prefix of
    the other ('Ramp Jobs' ~ 'Ramp Business Corporation'); that is only safe
    when the token came from the employer's own domain, otherwise a guessed
    "capital" board for a company called Capital would claim Capital One."""
    b = _words(_BOARD_NOISE.sub(" ", board_name or ""))
    e = _words(employer_name)
    if not b or not e or len("".join(b)) < 4:
        return False
    if b == e:
        return True
    # The board may abbreviate the employer's name, never extend it: "LinkedIn
    # Partner Sandbox - RSC" is not LinkedIn's careers board.
    if partial and len(b) < len(e) and b == e[: len(b)]:
        return True
    # One side wrote the name as a single token: "GitLab" vs "Git Lab".
    return "".join(b) == "".join(e)


def domain_root(domain: str | None) -> str | None:
    if not domain:
        return None
    parts = domain.lower().removeprefix("www.").split(".")
    root = parts[-2] if len(parts) >= 2 else parts[0]
    if root in ("co", "com", "ac", "org", "net") and len(parts) >= 3:
        root = parts[-3]
    return root


def token_guesses(name: str, domain: str | None) -> list[str]:
    out: list[str] = []
    if domain_root(domain):
        out.append(domain_root(domain))
    w = _words(name)
    if w:
        out += ["".join(w), "-".join(w)]
        if len(w[0]) >= 4:
            out.append(w[0])
    seen, uniq = set(), []
    for t in out:
        if len(t) >= 3 and t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq[:4]


def _page_title(client: httpx.Client, url: str) -> str:
    r = client.get(url)
    if r.status_code != 200:
        return ""
    m = _TITLE.search(r.text)
    return m.group(1).strip() if m else ""


def _probe(client: httpx.Client, token: str) -> list[tuple[str, dict, str]]:
    """(ats, config, board display name) for every platform where `token` is live."""
    hits = []
    r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{token}")
    if r.status_code == 200:
        hits.append(("greenhouse", {"board": token}, (r.json() or {}).get("name") or ""))
    r = client.get(f"https://api.lever.co/v0/postings/{token}", params={"limit": 1, "mode": "json"})
    if r.status_code == 200 and isinstance(r.json(), list):
        hits.append(("lever", {"company": token}, _page_title(client, f"https://jobs.lever.co/{token}")))
    r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{token}")
    if r.status_code == 200:
        hits.append(("ashby", {"org": token}, _page_title(client, f"https://jobs.ashbyhq.com/{token}")))
    return hits


def find_board(name: str, domain: str | None) -> dict | None:
    """The best identity-checked board for this employer, with its job count.

    Every platform is probed and every passing board kept, because the first
    hit isn't necessarily the employer's: Greenhouse's `ramp` board belongs to a
    one-job company called "RAMP", while Ramp's real board is on Ashby. An
    exact name match beats a partial one; among equals, the board with more
    open jobs wins, since a company's real board is the active one.
    """
    root = domain_root(domain)
    candidates: list[dict] = []
    with httpx.Client(headers=UA, timeout=15, follow_redirects=True) as client:
        for token in token_guesses(name, domain):
            try:
                hits = _probe(client, token)
            except (httpx.HTTPError, ValueError):
                continue
            for ats, config, board_name in hits:
                if not names_match(board_name, name, partial=token == root):
                    continue
                try:
                    n = len(connectors.get(ats).fetch(config, descriptions=False))
                except Exception:
                    continue
                # An empty board proves nothing (KPMG has a dormant Lever board
                # and hires through Workday), and claiming it would stop Workday
                # discovery from ever trying this employer.
                if n == 0:
                    continue
                exact = names_match(board_name, name, partial=False)
                candidates.append({"ats": ats, "config": config, "board_name": board_name, "jobs": n, "exact": exact})
            if any(c["exact"] for c in candidates):
                break  # later tokens are weaker guesses than an exact match
    if not candidates:
        return None
    return max(candidates, key=lambda c: (c["exact"], c["jobs"]))


def discover_boards(top: int = 200, only: str | None = None, workers: int = 8, category: str | None = None) -> list[dict]:
    """Probe the heaviest sponsors that have no verified board yet."""
    with session() as s:
        q = s.query(Employer).filter(Employer.ats_verified_at.is_(None))
        if only:
            q = q.filter(Employer.slug == only)
        else:
            if category:
                q = q.filter(Employer.exempt_category == category)
            q = q.order_by(Employer.lca_count.desc().nullslast()).limit(top)
        targets = [{"slug": e.slug, "name": e.name, "domain": e.domain, "lca": e.lca_count or 0} for e in q.all()]

    found: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(find_board, t["name"], t["domain"]): t for t in targets}
        for fut in as_completed(futs):
            t = futs[fut]
            try:
                hit = fut.result()
            except Exception:
                hit = None
            if hit:
                found.append({**t, **hit})

    # The LCA data lists some companies under several legal entities ("Point72 LP" and "Point72
    # Asset Management LP"), which all resolve to one board. Like Workday
    # discovery, only the biggest sponsor owns it, including against boards
    # verified in earlier runs, so no posting is crawled and shown twice.
    def endpoint(ats: str, config: dict) -> tuple:
        return (ats, tuple(sorted(config.items())))

    now = dt.datetime.now(dt.timezone.utc)
    with session() as s:
        owner: dict[tuple, tuple[int, str]] = {}
        for e in s.query(Employer).filter(Employer.ats_verified_at.isnot(None), Employer.ats.in_(["greenhouse", "lever", "ashby"])):
            owner[endpoint(e.ats, e.ats_config or {})] = (e.lca_count or 0, e.slug)
        for h in found:
            k = endpoint(h["ats"], h["config"])
            if k not in owner or h["lca"] > owner[k][0]:
                owner[k] = (h["lca"], h["slug"])

        kept = []
        for h in found:
            emp = s.query(Employer).filter_by(slug=h["slug"]).one()
            # Re-check under the session: a concurrent verify may have landed.
            if emp.ats_verified_at is not None:
                continue
            k = endpoint(h["ats"], h["config"])
            if owner[k][1] != h["slug"]:
                emp.notes = (emp.notes or "") + f" [shares {h['ats']} board with {owner[k][1]}; crawled there]"
                continue
            emp.ats, emp.ats_config, emp.ats_verified_at = h["ats"], h["config"], now
            kept.append(h)
        # A board this run assigned that an earlier-verified, bigger sibling
        # already owned can't happen (owner prefers the bigger), but an earlier
        # smaller owner must give the board up.
        for k, (_, slug) in owner.items():
            for e in s.query(Employer).filter(Employer.ats == k[0], Employer.ats_verified_at.isnot(None), Employer.slug != slug):
                if endpoint(e.ats, e.ats_config or {}) == k:
                    e.ats_verified_at = None
                    e.notes = (e.notes or "") + f" [shares {k[0]} board with {slug}; crawled there]"
        s.commit()
    return kept


def discover_jsonld(top: int = 100, only: str | None = None, workers: int = 4) -> list[dict]:
    """Try the JSON-LD connector on employers with no crawlable board,
    heaviest H-1B sponsors first. A site is kept only if a real fetch returns
    postings, the same bar as every other platform."""
    from .connectors import REGISTRY
    from .connectors.jsonld import JsonLdConnector

    conn = JsonLdConnector()
    # A detected platform we have a connector for is better served by
    # `jobsmith verify`; JSON-LD is for the rest (no platform found, or one we
    # can't crawl, like Taleo or PageUp).
    others = [a for a in REGISTRY if a != "jsonld"]
    with session() as s:
        q = s.query(Employer).filter(Employer.domain.isnot(None))
        if only:
            q = q.filter(Employer.slug == only)
        else:
            q = q.filter(Employer.ats_verified_at.is_(None), or_(Employer.ats.is_(None), Employer.ats.notin_(others)))
            q = q.order_by(Employer.lca_count.desc().nullslast()).limit(top)
        targets = [{"id": e.id, "slug": e.slug, "name": e.name, "domain": e.domain, "start": e.careers_url} for e in q.all()]

    def try_one(t: dict) -> dict | None:
        try:
            cfg = conn.resolve({"start": t["start"]} if t["start"] else {}, t)
            if not cfg:
                return None
            jobs = conn.fetch(cfg, limit=5)
            return {**t, "config": cfg, "jobs": len(jobs)} if jobs else None
        except Exception:
            return None

    found = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for f in pool.map(try_one, targets):
            if not f:
                continue
            found.append(f)
            # Saved as found, so a stopped run keeps its work.
            with session() as s:
                emp = s.get(Employer, f["id"])
                if emp.ats_verified_at is None:
                    note = f" [jsonld: {emp.ats} board not crawlable]" if emp.ats else ""
                    emp.ats, emp.ats_config = "jsonld", f["config"]
                    emp.ats_verified_at = dt.datetime.now(dt.timezone.utc)
                    emp.notes = (emp.notes or "") + note
                s.commit()
    dedupe_jsonld()
    return found


def dedupe_jsonld() -> list[str]:
    """One crawler per careers site. CVS Health's site was claimed by five of
    its LCA entities (Aetna, Caremark, CVS Pharmacy...), so every posting
    would be crawled and shown five times. The entities are genuinely
    distinct filers, so all stay, but only the largest sponsor owns the site,
    as with Workday boards. Returns the slugs demoted."""
    demoted = []
    with session() as s:
        by_base: dict[str, list[Employer]] = {}
        for e in s.query(Employer).filter(Employer.ats == "jsonld", Employer.ats_verified_at.isnot(None)):
            by_base.setdefault((e.ats_config or {}).get("base", ""), []).append(e)
        for base, emps in by_base.items():
            if not base or len(emps) < 2:
                continue
            emps.sort(key=lambda e: e.lca_count or 0, reverse=True)
            for e in emps[1:]:
                e.ats_verified_at = None
                e.notes = (e.notes or "") + f" [duplicate job board; crawled under {emps[0].slug}]"
                demoted.append(e.slug)
        s.commit()
    return demoted
