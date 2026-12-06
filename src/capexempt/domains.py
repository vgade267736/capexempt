"""Find an employer's website domain from its name, and prove it.

DOL's LCA data has no website field, and the domain is what platform
detection, board discovery and JSON-LD discovery start from. So candidates
are guessed from the name (stanford.edu, cognizant.com, alleninstitute.org)
and each is accepted only if the site's own homepage names the employer.

The proof has to be strict, because a short name collides: allen.com is not
the Allen Institute. Rules, on the homepage's <title> and og:site_name:

- a `.edu` guess for a college needs one distinctive name word in the title
  (`.edu` is only issued to accredited US institutions);
- a one-word name ("Apple Inc.") needs that word;
- a name with one distinctive word among generic ones ("Boston Consulting
  Group") needs its opening two words together (boston.com says "Boston");
  an institution's needs its whole name (washington.edu is not Washington
  University in St. Louis);
- anything else needs two distinctive name words in the title.

Measured against 300 employers whose domains were already known (Dec 2026),
the guesses that disagreed were almost all the employer's other real domain
(fidelity.com vs fmr.com); recall is about a third. A missing domain is
preferable to a wrong one: it only means fewer discovery paths.

Each homepage fetch obeys robots.txt and sends the honest user agent.
"""

from __future__ import annotations

import re
import socket
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from .db import Employer, session
from .robots import Robots

UA = "capexempt/0.1 (open-source job-search tool)"
_LEGAL = {"inc", "llc", "llp", "lp", "pllc", "pc", "corp", "corporation", "co", "company", "ltd", "limited", "plc",
          "us", "usa", "na", "the", "of", "and", "for", "at", "in", "on", "dba", "group", "holdings", "services"}
_GENERIC = {"university", "college", "institute", "school", "center", "centre", "hospital", "health", "medical",
            "system", "systems", "technology", "technologies", "solutions", "international", "global", "research",
            "foundation", "national", "american", "america", "state", "community", "trustees", "regents", "board",
            # Ordinary words that start many company names and collide as a
            # domain on their own (general.com, management.org, capital.com).
            "general", "management", "mobile", "digital", "data", "consulting", "partners", "capital", "care",
            "first", "united", "advanced", "applied", "people", "tech", "software", "bank", "financial",
            "insurance", "network", "networks", "energy", "enterprise", "enterprises", "associates", "staffing",
            "information", "infotech", "labs", "studio", "media", "life", "sciences", "science", "clinic"}


_INSTITUTION = {"university", "college", "institute", "hospital", "medical", "school", "foundation",
                "laboratory", "laboratories", "clinic"}


def name_words(name: str) -> list[str]:
    # Hyphens stay inside a word: "T-Mobile" is t-mobile.com, not mobile.org.
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", name.lower().replace("&", " and ").replace(".com", ""))
    return [w for w in words if w not in _LEGAL and len(w) >= 2]


def candidates(name: str, category: str | None) -> list[tuple[str, str]]:
    """(domain, how) guesses, most likely first."""
    words = name_words(name)
    distinct = [w for w in words if w not in _GENERIC and len(w) >= 3]
    if not words:
        return []
    out: list[tuple[str, str]] = []
    if category == "higher_ed":
        out += [(f"{w}.edu", "edu") for w in distinct[:2]]
    first = words[0]
    # Companies are .com; .org is for the nonprofit categories, where a
    # company's .org is usually someone else (headstrong.org).
    tlds = ["org", "com"] if category in ("affiliated_nonprofit", "nonprofit_research", "gov_research") else ["com"]
    for tld in tlds:
        out.append((f"{first}.{tld}", "first"))
        if len(words) >= 2 and words[1] not in _GENERIC:
            out.append((f"{words[0]}{words[1]}.{tld}", "pair"))
    # Squatters register strings like universitycalifornialosangeles.com.
    if 2 <= len(words) <= 4 and not any(w in _GENERIC for w in words):
        out.append((f"{''.join(words)}.com", "joined"))
    if category == "gov_research":
        out.append((f"{first}.gov", "gov"))
    return list(dict.fromkeys(out))[:8]


def _resolves(host: str) -> bool:
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def _homepage_text(client: httpx.Client, domain: str) -> tuple[str, str] | None:
    """(title text, final host) of the domain's homepage, if robots allows."""
    for host in (f"www.{domain}", domain):
        if not _resolves(host):
            continue
        try:
            rb = client.get(f"https://{host}/robots.txt", timeout=10)
            robots = Robots(rb.text if rb.status_code == 200 else "", UA)
            if not robots.allowed(f"https://{host}/"):
                return None
            r = client.get(f"https://{host}/", timeout=12)
        except httpx.HTTPError:
            continue
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
            continue
        soup = BeautifulSoup(r.text[:300_000], "html.parser")
        bits = [soup.title.get_text(" ") if soup.title else ""]
        for prop in ("og:site_name", "og:title", "application-name"):
            tag = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
            if tag and tag.get("content"):
                bits.append(tag["content"])
        return " ".join(bits).lower(), urlparse(str(r.url)).netloc.lower()
    return None


def proven(name: str, category: str | None, domain: str, how: str, title: str, final_host: str = "") -> bool:
    words = name_words(name)
    distinct = [w for w in dict.fromkeys(words) if w not in _GENERIC]
    hits = [w for w in dict.fromkeys(words) if re.search(rf"\b{re.escape(w)}\b", title)]
    # A redirect to a domain that shares nothing with the name is someone
    # else's site (wd.com -> a liquidator's page).
    final_stem = _registrable(final_host).split(".")[0] if final_host else domain.split(".")[0]
    if final_host and not (words[0] in final_stem or final_stem in "".join(words)
                           or any(w in final_stem for w in distinct)):
        return False
    if len(words) == 1:
        return len(words[0]) >= 4 and words[0] in hits
    # Institutions share their one distinctive word with other institutions
    # (Washington University vs washington.edu, Ohio State vs ohio.edu): the
    # whole name has to be on the page.
    flat = " ".join(re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", title))
    institution = category in ("higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research") \
        or how == "edu" or bool(_INSTITUTION & set(words))
    if institution and (len(distinct) <= 1 or _INSTITUTION & set(words)):
        # howardhughes.com is a real-estate company, not the Medical Institute.
        return " ".join(words) in flat
    # One distinctive word among generic ones ("Boston Consulting Group",
    # "Computer Sciences"): the word alone is a different site (boston.com),
    # so the name's opening two words must appear together.
    if len(distinct) <= 1:
        return " ".join(words[:2]) in flat
    # The first word alone names the employer only when it is the name's one
    # distinctive word ("Cognizant Technology Solutions"); otherwise it
    # collides (Capital One -> capital.com, Boston Consulting -> boston.com).
    if len(distinct) <= 1:
        return bool(distinct) and distinct[0] in hits and len(distinct[0]) >= 4
    return len([w for w in hits if w in distinct]) >= 2


def _registrable(host: str) -> str:
    parts = host.removeprefix("www.").split(".")
    keep = 3 if len(parts) >= 3 and parts[-2] in ("co", "com", "ac", "org", "net", "edu") and len(parts[-1]) == 2 else 2
    return ".".join(parts[-keep:])


def find_domain(name: str, category: str | None, client: httpx.Client | None = None) -> tuple[str, str] | None:
    """(domain, evidence) or None."""
    own = client is None
    client = client or httpx.Client(headers={"User-Agent": UA}, follow_redirects=True)
    try:
        for domain, how in candidates(name, category):
            page = _homepage_text(client, domain)
            if not page:
                continue
            title, final_host = page
            if proven(name, category, domain, how, title, final_host):
                final = _registrable(final_host) or domain
                return final, f"homepage title {title[:80]!r}"
        return None
    finally:
        if own:
            client.close()


def fill_missing(top: int = 500, workers: int = 12, dry_run: bool = False, only_known: bool = False) -> dict:
    """Guess and prove domains for the heaviest sponsors that lack one. With
    `only_known`, run on employers that already have a domain and report how
    often the guess agrees (the accuracy check), changing nothing."""
    with session() as s:
        q = s.query(Employer.id, Employer.name, Employer.exempt_category, Employer.domain)
        q = q.filter(Employer.domain.isnot(None)) if only_known else q.filter(Employer.domain.is_(None))
        rows = q.order_by(Employer.lca_count.desc().nullslast()).limit(top).all()

    def one(row):
        with httpx.Client(headers={"User-Agent": UA}, follow_redirects=True) as client:
            try:
                return row, find_domain(row.name, row.exempt_category, client)
            except Exception:
                return row, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, rows))

    found = [(r, hit) for r, hit in results if hit]
    report = {"checked": len(rows), "found": len(found)}
    if only_known:
        agree = [(r, h) for r, h in found if _registrable(r.domain.lower()) == h[0]]
        report["agree"] = len(agree)
        report["disagree"] = [(r.name, r.domain, h[0]) for r, h in found if _registrable(r.domain.lower()) != h[0]][:30]
        return report
    if not dry_run:
        with session() as s:
            for r, (domain, evidence) in found:
                emp = s.get(Employer, r.id)
                if emp.domain is None:
                    emp.domain = domain
                    emp.notes = (emp.notes or "") + f" [domain {domain}: {evidence}]"
            s.commit()
    report["examples"] = [(r.name, h[0]) for r, h in found[:15]]
    return report
