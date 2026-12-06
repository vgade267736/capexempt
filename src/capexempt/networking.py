"""Networking for a job: who to reach out to, and what to say.

Finding the people is done with search links, not scraping: LinkedIn's terms
forbid automated collection of profiles, and a search the user opens in their
own logged-in browser returns better results anyway. Three searches cover the
useful contacts: the company's recruiters, likely hiring managers for this
team, and alumni of the user's school who work there.

The messages are drafted by the configured model from the job and the
candidate's facts, under the same rule as everything else: nothing the fact
bank doesn't support. The LinkedIn connection note respects the 300-character
limit (checked here, not trusted to the model).
"""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from . import llm
from .profile import Profile

NOTE_LIMIT = 300

_SCHEMA = {
    "type": "object",
    "properties": {
        "connection_note": {"type": "string"},
        "message": {"type": "string"},
        "talking_points": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["connection_note", "message", "talking_points"],
    "additionalProperties": False,
}

_SYSTEM = f"""You draft networking outreach for a job seeker contacting people at a \
company where they are applying.

Return:
- connection_note: a LinkedIn connection request note, under {NOTE_LIMIT} characters. \
Mention the specific role and one concrete, relevant thing from the candidate's facts.
- message: a short follow-up message (under 120 words) for a recruiter or hiring \
manager: who they are, why this role, one or two relevant results, a light ask \
(a quick chat or a referral if appropriate).
- talking_points: 3 short points the candidate could raise in a conversation.

Rules: use only the candidate facts given; never invent experience, numbers or \
connections. No placeholders like [Name]: start with "Hi," instead. Plain and \
specific, not salesy."""

# A separator is a comma, a paren, or a dash with a space on at least one side,
# so "Engineer- LLM" splits but "Fine-tuning" doesn't.
_SPLIT = re.compile(r",\s*|\(|\s+[-–—]\s*|\s*[-–—]\s+")
_LEVEL = re.compile(r"\b(senior|sr\.?|staff|principal|lead|junior|jr\.?|associate|[ivx]{1,3})\b", re.I)
_FUNCTION = re.compile(r"\s*\b(engineer|developer|scientist|analyst|specialist|architect|programmer)s?\b\s*$", re.I)
_LEGAL = re.compile(r"[,\s]+(inc|llc|l\.l\.c|corp|corporation|co|company|ltd|limited|l\.?p|l\.?l\.?p|plc|pbc|holdings)\.?$", re.I)


def company_name(name: str) -> str:
    """"Airbnb, Inc." -> "Airbnb": the legal name makes a poor search phrase."""
    n = (name or "").strip()
    while True:
        m = _LEGAL.search(n)
        if not m:
            return n
        n = n[: m.start()].strip(" ,")


_FAMILY_NOUN = {"engineer": "Engineering", "developer": "Engineering", "programmer": "Engineering",
                "architect": "Engineering", "scientist": "Science", "analyst": "Analytics", "specialist": ""}


def _team(title: str) -> str:
    """What a hiring manager for this role leads. A named team wins ("Software
    Engineer, Data Platform" -> "Data Platform"); otherwise the role family
    ("Principal Machine Learning Engineer" -> "Machine Learning"), widened when
    it's a single generic word ("Senior Software Engineer" -> "Software
    Engineering")."""
    parts = [p.strip(" )") for p in _SPLIT.split(title or "") if p and p.strip(" )")]
    if len(parts) > 1:
        team = _LEVEL.sub("", parts[-1]).strip()
        if team and not re.search(r"\b(remote|hybrid|usa?|united states|new grad)\b", team, re.I):
            return " ".join(team.split()[:4])
    first = parts[0] if parts else (title or "")
    core = _LEVEL.sub("", first).strip()
    fn = _FUNCTION.search(core)
    family = _FUNCTION.sub("", core).strip() or core
    if fn and len(family.split()) == 1:
        noun = _FAMILY_NOUN.get(fn.group(1).lower().rstrip("s"), "")
        family = f"{family} {noun}".strip()
    return re.sub(r"\s+", " ", family)[:60]


def _li(query: str) -> str:
    return f"https://www.linkedin.com/search/results/people/?keywords={quote_plus(query)}"


def _google(query: str) -> str:
    return f"https://www.google.com/search?q={quote_plus(query)}"


def contacts(company: str, title: str, prof: Profile) -> list[dict]:
    company = company_name(company)
    team = _team(title)
    school = ((prof.education or [{}])[0] or {}).get("school") or ""
    out = [
        {"who": "Recruiters", "why": "They own the pipeline for this role and can confirm it's still open.",
         "linkedin": _li(f'"{company}" recruiter'),
         "google": _google(f'site:linkedin.com/in "{company}" "technical recruiter" OR "talent acquisition"')},
        {"who": f"Hiring manager ({team})", "why": "The person this role reports to; a short note can get your resume read.",
         "linkedin": _li(f'"{company}" "{team}" manager'),
         "google": _google(f'site:linkedin.com/in "{company}" "{team}" ("engineering manager" OR "manager" OR "director")')},
    ]
    if school:
        out.append({"who": f"Alumni ({school})", "why": "A shared school is the easiest warm introduction.",
                    "linkedin": _li(f'"{company}" "{school}"'),
                    "google": _google(f'site:linkedin.com/in "{company}" "{school}"')})
    return out


def drafts(prof: Profile, company: str, title: str, description: str | None) -> dict:
    company = company_name(company)
    facts = "\n".join(f"- {f.text}" for f in prof.facts)
    user = f"ROLE: {title} at {company}\n{(description or '')[:3500]}\n\nCANDIDATE FACTS:\n{facts}"
    data = llm.complete_json(_SYSTEM, user, _SCHEMA, max_tokens=1500, thinking=False)
    note = (data.get("connection_note") or "").strip().replace("[Name]", "").replace("[NAME]", "")
    if len(note) > NOTE_LIMIT:
        # Trim at a sentence (or word) boundary rather than mid-word.
        cut = note[:NOTE_LIMIT]
        note = cut[: max(cut.rfind(". ") + 1, cut.rfind(" "))].rstrip() or cut
    return {
        "connection_note": note,
        "message": (data.get("message") or "").strip().replace("[Name]", "").replace("[NAME]", ""),
        "talking_points": [t.strip() for t in data.get("talking_points") or [] if t.strip()][:5],
    }


def outreach(prof: Profile, company: str, title: str, description: str | None) -> dict:
    return {"contacts": contacts(company, title, prof), **drafts(prof, company, title, description)}
