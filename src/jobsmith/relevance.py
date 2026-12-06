"""Rule-based relevance scoring and disqualification.

v1 is deliberately rules-only: it's transparent, free, and instant, and it gets
the feed to a reviewable size. Embedding similarity against a profile (pgvector
is already installed) is the v2 upgrade — it only pays off once the rules are
letting through more than you want to read.
"""

from __future__ import annotations

import re

# A posting matching any of these is never surfaced. Getting this list right is
# the single highest-leverage filter in the app: these postings are unwinnable,
# and every one that reaches you costs real time.
DISQUALIFIERS: list[tuple[str, str]] = [
    (r"will not sponsor", "explicitly no sponsorship"),
    (r"unable to sponsor", "explicitly no sponsorship"),
    (r"not able to sponsor", "explicitly no sponsorship"),
    (r"do(?:es)? not provide (?:visa )?sponsorship", "explicitly no sponsorship"),
    (r"no visa sponsorship", "explicitly no sponsorship"),
    (r"without (?:the need for )?(?:current or future )?sponsorship", "no sponsorship"),
    (r"sponsorship is not available", "explicitly no sponsorship"),
    (r"must be a (?:us|u\.s\.) citizen", "US citizens only"),
    (r"(?:us|u\.s\.) citizenship (?:is )?(?:is )?required", "US citizens only"),
    (r"active (?:ts/sci|top secret|secret) clearance", "clearance required"),
    (r"ability to obtain (?:a )?(?:ts/sci|security) clearance", "clearance required"),
]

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
    if not text:
        return None
    low = text.lower()
    found = [reason for pattern, reason in DISQUALIFIERS if re.search(pattern, low)]
    return "; ".join(dict.fromkeys(found))[:200] or None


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
