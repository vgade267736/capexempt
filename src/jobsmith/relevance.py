"""Rule-based relevance scoring and disqualification.

v1 is deliberately rules-only: it's transparent, free, and instant, and it gets
the feed to a reviewable size. Embedding similarity against a profile (pgvector
is already installed) is the v2 upgrade — it only pays off once the rules are
letting through more than you want to read.
"""

from __future__ import annotations

import re

# Work-authorization signals a posting states about itself. Each is a code the
# job card shows as an indicator; the restrictive ones also feed
# eligibility.py, which hides a posting only from users it rules out. Patterns
# were checked against ~21,700 real descriptions (Dec 2026); the comments say
# which real wordings they exist for.
_NO_SPONSOR = [
    r"will not (?:be able to )?sponsor", r"(?:unable|not able) to sponsor", r"can ?not sponsor", r"cannot sponsor",
    r"do(?:es)? not (?:provide|offer|support) (?:visa |h-?1b |immigration )?sponsorship",
    r"(?:not|unable to) (?:currently )?(?:offer|provide) (?:visa |h-?1b |immigration )?sponsorship",
    # "WGU is not able to provide visa sponsorship", "we're unable to provide…"
    r"(?:not|unable|n't)\b[^.]{0,25}\b(?:offer|provide|support|sponsor)\b[^.]{0,20}sponsorship",
    r"no (?:visa|h-?1b|immigration|work authorization) sponsorship",
    # Not "without sponsorship for an export license" (Cloudflare's export
    # control wording, which says nothing about visas).
    r"without (?:the need for )?(?:current or future )?(?:employer |visa )?sponsorship(?! for an? export)",
    r"sponsorship (?:is|will) not (?:be )?(?:available|provided|offered)",
    r"sponsorship available\s*[:?-]?\s*no\b",  # "Sponsorship Available: No" (a structured field)
    r"not eligible for (?:visa )?sponsorship",
]
_SPONSORS = [
    r"sponsorship available\s*[:?-]?\s*yes\b",
    # "will sponsor the appropriate work visa"; a visa word must follow, so
    # "we can sponsor your conference trip" doesn't count.
    r"(?:will|can|able to|happy to) sponsor\b[^.]{0,40}(?:visa|h-?1b|immigration|work authori|work permit|green card)",
    r"(?:visa|h-?1b|university|employer|immigration) sponsorship (?:is |may be )?(?:available|offered|provided|possible)",
    r"(?:offer|offers|provide|provides) (?:visa |h-?1b |immigration )sponsorship",
]
# "Citizen *or* permanent resident" (and ITAR "U.S. person") admits green-card
# holders; 597 postings say "must be a U.S. citizen or national, U.S.
# permanent resident…", which a bare citizenship pattern would misread.
_US_PERSONS = [
    r"citizens?(?: or national)?,? (?:or |and/or )?(?:a )?(?:u\.?s\.? )?(?:lawful )?permanent residents?",
    r"green card holders?", r"u\.?s\.? persons?\b", r"lawful permanent residen",
]
_CITIZENS = [
    r"must be (?:a )?(?:us|u\.s\.|united states) citizens?", r"(?:us|u\.s\.|united states) citizenship (?:is )?required",
    r"requires? (?:that the candidate selected be )?(?:a )?(?:us|u\.s\.) citizen", r"be a (?:us|u\.s\.) citizen in order",
]
_CLEARANCE = [
    r"active (?:ts/sci|top secret|secret|doe [lq]|q|l) (?:security )?clearance",
    r"active (?:ts|ts/sci|top secret|secret|doe)\b[^.]{0,20}\bclearance",  # "an active TS or DOE Clearance"
    r"(?:obtain|maintain|hold|possess)(?: and maintain)? (?:an? )?(?:active )?(?:u\.?s\.? )?(?:government |federal )?(?:security|ts/sci|top secret|secret) clearance",
    r"(?:security|ts/sci|top secret|secret) clearance (?:is |will be )?required",
    r"ability to obtain (?:a )?(?:ts/sci|security|government) clearance",
]

# Code -> the reason stored in `Job.disqualified` (eligibility matches these).
RESTRICTION_REASON = {
    "no_sponsorship": "no sponsorship",
    "citizens_only": "US citizens only",
    "us_persons": "US citizens or permanent residents only",
    "clearance": "clearance required",
}


def _any(patterns: list[str], low: str, not_before: str | None = None) -> bool:
    """Whether any pattern matches, skipping matches whose preceding words
    match `not_before` (a negation, or "nice to have" for a requirement)."""
    for p in patterns:
        for m in re.finditer(p, low):
            if not_before and re.search(not_before, low[max(0, m.start() - 140):m.start()]):
                continue
            return True
    return False


# Negation just before a positive sponsorship statement.
_NEGATED = r"\b(?:not|no|unable|cannot|can't|won't|n't)\b[^.]{0,30}$"
# A clearance in a wish list is a bonus, not a requirement ("it would be
# impressive if you have: active TS/SCI").
_PREFERRED = r"(?:preferred|nice to have|a plus|bonus|impressive|desired|ideally|advantageous)[^.]{0,140}$"


def work_auth_signals(text: str | None) -> list[str]:
    """Codes for what a posting says about work authorization: "sponsors",
    "no_sponsorship", "citizens_only", "us_persons", "clearance"."""
    if not text:
        return []
    low = re.sub(r"\s+", " ", text.lower())
    out = []
    no_sponsor = _any(_NO_SPONSOR, low)
    if no_sponsor:
        out.append("no_sponsorship")
    elif _any(_SPONSORS, low, _NEGATED):
        out.append("sponsors")
    persons = _any(_US_PERSONS, low)
    if persons:
        out.append("us_persons")
    elif _any(_CITIZENS, low):
        out.append("citizens_only")
    if _any(_CLEARANCE, low, _PREFERRED):
        out.append("clearance")
    return out


# Kept for callers that only need the restrictions.
DISQUALIFIERS = RESTRICTION_REASON


# Weighted signal. Title matches count for more than body matches — a job whose
# *title* is "Data Scientist" is a different thing from one that mentions the
# phrase in a list of adjacent teams.
TITLE_SIGNALS: dict[str, float] = {
    r"\b(?:machine learning|ml)\s+engineer": 1.0,
    r"\bdata scien": 1.0,
    r"\bresearch (?:software|data)?\s*engineer": 1.0,
    r"\bhpc\b|high[- ]performance computing": 1.0,
    r"\bcomputational scien": 1.0,
    r"\bscientific (?:software|comput|programm)": 1.0,
    r"\bsoftware (?:engineer|developer|development|architect)": 0.9,
    r"\bdata engineer": 0.9,
    r"\bml ?ops\b|\bmlops\b": 0.9,
    r"\bai\b|artificial intelligence|deep learning": 0.8,
    r"\bbioinformatic|computational biolog|\bgenomic": 0.8,
    r"\bapplication (?:developer|engineer)|\bprogrammer": 0.8,
    r"\bfull[- ]?stack|\bback[- ]?end|\bfront[- ]?end": 0.7,
    r"\bdevops\b|\bsite reliability|\bsre\b|\bplatform engineer": 0.7,
    r"\bcloud (?:engineer|architect|administrator)": 0.7,
    r"\bstatistician|\bbiostatistic": 0.7,
    r"\bdata (?:analyst|architect|manager|specialist)": 0.65,
    r"\bbusiness intelligence|\bbi developer|\banalytics": 0.6,
    r"\bresearch (?:associate|scientist|specialist)": 0.6,
    r"\bsystems? (?:engineer|administrator|analyst|architect)": 0.55,
    r"\bdatabase (?:administrator|engineer|developer)": 0.55,
    r"\bnetwork engineer|\bsecurity engineer|\bcyber": 0.5,
    r"\bweb developer|\bweb engineer": 0.5,
    r"\bit\b.*\b(?:analyst|specialist|engineer|architect)": 0.5,
    r"\bpostdoc": 0.5,
    r"\bengineer\b": 0.4,   # catch-all, deliberately weak
    r"\bdeveloper\b": 0.4,
    r"\banalyst\b": 0.35,
}

BODY_SIGNALS: dict[str, float] = {
    r"\bpython\b": 0.25,
    r"\bpytorch\b|\btensorflow\b": 0.3,
    r"\bslurm\b|\bmpi\b|\bcuda\b": 0.4,
    r"\bkubernetes\b|\bdocker\b": 0.2,
    r"\bspark\b|\bhadoop\b|\bdask\b": 0.25,
    r"\bsql\b": 0.15,
    r"\bc\+\+\b": 0.2,
    r"\bgpu\b|\bsupercomput": 0.35,
    r"\bllm\b|large language model": 0.3,
    r"\baws\b|\bgcp\b|\bazure\b": 0.15,
}

# Roles that may match a title signal but aren't what you want. A hit here also
# fails the prescreen outright, so these never cost a description fetch.
NEGATIVE_TITLE: dict[str, float] = {
    r"\bfaculty\b|\bprofessor\b|\blecturer\b|\binstructor\b|\bopen rank\b": -1.0,
    r"\bstudent\b|\bintern\b|\bwork[- ]study\b|\bfellowship\b": -1.0,
    r"\bnurse\b|\bnursing\b|\bclinical\b|\bphysician\b|\bveterinar\b": -1.0,
    r"\btherapist\b|\bpharmac\b|\bsurgeon\b|\bdental\b|\bradiolog\b": -1.0,
    r"\bcustodial\b|\bteacher\b|\bcoach\b|\blibrarian\b|\bdining\b": -1.0,
    r"\bpolice\b|\bathletic\b|\bgroundskeep\b|\bmaintenance\b|\btrades\b": -1.0,
    r"\btemporary\b|\bcasual\b|\bper diem\b|\bpart[- ]time\b": -0.6,
    r"\bfinancial analyst\b|\baccounting\b|\bbudget analyst\b|\bhr analyst\b": -0.8,
    r"\bmanager\b|\bdirector\b|\bhead of\b|\bdean\b|\bchair\b": -0.3,
}


def title_prescreen(title: str) -> bool:
    """Is this title worth fetching a description for?

    Descriptions cost one HTTP round-trip each, and a big university job board is
    overwhelmingly nurses, custodians and administrators. Screening on the title
    first cuts a 2,000-posting crawl to the ~100 that could plausibly matter.
    """
    t = (title or "").lower()
    if any(re.search(p, t) for p in NEGATIVE_TITLE):
        return False
    return any(re.search(p, t) for p in TITLE_SIGNALS)


def disqualify(text: str | None) -> str | None:
    """Every hard restriction the posting states, "; "-joined: a posting can
    rule out both sponsorship and non-citizens, and which one matters depends
    on the user (see eligibility.py)."""
    reasons = [RESTRICTION_REASON[c] for c in work_auth_signals(text) if c in RESTRICTION_REASON]
    return "; ".join(reasons)[:200] or None


def score(title: str, description: str | None) -> tuple[float, list[str]]:
    """Return (0..1 relevance, human-readable reasons).

    Reasons are stored so a surprising ranking can always be explained — the
    ranker is worth nothing if you don't trust it enough to skip what it buries.
    """
    t = (title or "").lower()
    d = (description or "").lower()
    raw = 0.0
    reasons: list[str] = []

    for pattern, weight in TITLE_SIGNALS.items():
        if re.search(pattern, t):
            raw += weight
            reasons.append(f"title: {pattern} (+{weight})")

    for pattern, weight in NEGATIVE_TITLE.items():
        if re.search(pattern, t):
            raw += weight
            reasons.append(f"title penalty: {pattern} ({weight})")

    body = 0.0
    for pattern, weight in BODY_SIGNALS.items():
        if re.search(pattern, d):
            body += weight
            reasons.append(f"skill: {pattern} (+{weight})")
    # Cap the body contribution — a JD that name-drops every tool shouldn't
    # outrank one whose title is an exact match.
    raw += min(body, 1.2)

    return max(0.0, min(raw / 2.5, 1.0)), reasons
