"""Score jobs against a resume profile: its target titles and its skills.

The original ranker (relevance.py) is a hand-written list of title and skill
patterns for one person's search. This one derives both from the profile, so a
second profile aimed at "Data Engineer" ranks the same feed differently, and a
new user gets sensible matches without editing code.

score = 0.65 * title similarity + 0.35 * skill coverage, in 0..1.

Title similarity is the share of a target title's words found in the job title,
after normalizing the vocabulary ("developer" and "engineer" are the same job;
"ML" means "machine learning") and dropping level words, since seniority is a
filter, not a match signal. Skill coverage counts the profile's skills that
appear in the posting, saturating at six.
"""

from __future__ import annotations

import functools
import re

from .profile import Profile
from .relevance import NEGATIVE_TITLE, TITLE_SIGNALS, title_prescreen
from .relevance import score as rules_score

TITLE_WEIGHT, SKILL_WEIGHT = 0.65, 0.35
SKILLS_FOR_FULL_MARKS = 6

_LEVEL = {"senior", "sr", "staff", "principal", "lead", "junior", "jr", "associate", "entry", "level",
          "mid", "i", "ii", "iii", "iv", "v", "intern", "internship", "new", "grad", "graduate", "head", "chief"}
_STOP = {"and", "or", "of", "the", "a", "an", "for", "to", "in", "at", "with", "on", "remote", "hybrid",
         "us", "usa", "team", "full", "time", "part", "contract"}
_CANON = {
    "developer": "engineer", "development": "engineer", "programmer": "engineer", "dev": "engineer",
    "swe": "software engineer", "sde": "software engineer", "ml": "machine learning",
    "ai": "artificial intelligence", "bi": "business intelligence", "sre": "site reliability engineer",
    "devops": "devops", "fullstack": "full stack", "backend": "back end", "frontend": "front end",
    "analytics": "analyst", "analysis": "analyst", "scientist": "scientist",
}
# Rules hard negatives that stay hard: a nurse or a professor posting is never a
# match for a software profile, however its words line up. Level and manager
# penalties are dropped (levels are a filter now).
_HARD_NEGATIVE = [p for p, w in NEGATIVE_TITLE.items() if w <= -1.0 and "intern" not in p]


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9+#]+", (text or "").lower().replace("-", " "))
    out: list[str] = []
    for w in words:
        out.extend(_CANON.get(w, w).split())
    return [w for w in out if w not in _STOP and w not in _LEVEL]


# Job-function words every engineering title shares. Overlap on these alone
# says nothing: "Process Engineer" is not half a "Software Engineer".
_GENERIC = {"engineer", "analyst", "specialist", "scientist", "manager", "consultant", "administrator",
            "architect", "technician", "associate", "staff", "member", "technical", "officer", "coordinator"}
# Titles too vague to rule out without reading the posting.
_AMBIGUOUS = re.compile(r"technical staff|\bassociate\b|\bconsultant\b|\bspecialist\b|\bstaff\b", re.I)


def title_similarity(target: str, title: str) -> float:
    t, j = set(_tokens(target)), set(_tokens(title))
    if not t:
        return 0.0
    inter = t & j
    if not inter:
        return 0.0
    # Generic-only overlap is weak evidence, unless it is the whole target
    # ("Programmer Analyst" for a "Programmer Analyst" posting).
    if not (inter - _GENERIC) and inter != t:
        return min(0.3, len(inter) / len(t))
    return len(inter) / len(t)


def _skill_list(prof: Profile) -> list[str]:
    skills = prof.skills
    if isinstance(skills, dict):
        flat = [s for group in skills.values() for s in (group or [])]
    else:
        flat = list(skills or [])
    out = []
    for s in flat:
        s = str(s).strip()
        if s and s.lower() not in {x.lower() for x in out}:
            out.append(s)
    return out


@functools.lru_cache(maxsize=4096)
def _skill_re(skill: str) -> re.Pattern:
    # \b fails around "C++"/"C#"/".NET", so bound on non-word-ish characters.
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(skill.lower()) + r"(?![A-Za-z0-9])")


class Matcher:
    """Precomputed targets and skills for one profile."""

    def __init__(self, prof: Profile):
        self.profile_id = prof.id
        self.targets = prof.targets
        self.skills = _skill_list(prof)
        # Targets inferred from past titles under-describe what someone is
        # looking for (the hand-written rules knew this user wants ML and HPC
        # roles; their resume titles say "Software Developer"). Until targets
        # are set explicitly, the better of the two rankers wins, so switching
        # rankers never buries a job the old one surfaced.
        self.explicit = bool((prof.raw.get("meta") or {}).get("targets"))

    def score(self, title: str, description: str | None) -> tuple[float, list[str]]:
        low_title = (title or "").lower()
        if any(re.search(p, low_title) for p in _HARD_NEGATIVE):
            return 0.0, ["title: excluded role type"]
        best, best_target = 0.0, ""
        for t in self.targets:
            sim = title_similarity(t, title)
            if sim > best:
                best, best_target = sim, t
        text = f"{title}\n{description or ''}".lower()
        hits = [s for s in self.skills if _skill_re(s).search(text)]
        skill = min(len(hits), SKILLS_FOR_FULL_MARKS) / SKILLS_FOR_FULL_MARKS
        value = round(TITLE_WEIGHT * best + SKILL_WEIGHT * skill, 3)
        reasons = []
        if best_target:
            reasons.append(f"target: {best_target} ({best:.2f})")
        if hits:
            reasons.append("skills: " + ", ".join(hits[:8]))
        if not self.explicit:
            legacy, legacy_reasons = rules_score(title, description)
            if legacy > value:
                return round(legacy, 3), (["rules: " + r for r in legacy_reasons] + reasons)
        return value, reasons

    def screen(self, title: str) -> str:
        """"no" (never store), "yes" (fetch the description now) or "maybe"
        (store the listing; describe it in a slow background pass). The old
        catch-all rules ("engineer", "developer", "analyst") only ever make a
        title a maybe: they let process and equipment engineers through, and
        most of one 1,839-description crawl went on those."""
        low = (title or "").lower()
        if any(re.search(p, low) for p in _HARD_NEGATIVE):
            return "no"
        best = max((title_similarity(t, title) for t in self.targets), default=0.0)
        if best >= 0.5:
            return "yes"
        strong = max((w for p, w in TITLE_SIGNALS.items() if re.search(p, low)), default=0.0)
        if strong >= 0.6:
            return "yes"
        if best > 0 or strong > 0 or _AMBIGUOUS.search(low):
            return "maybe"
        return "no"

    def prescreen(self, title: str) -> bool:
        """Worth fetching a description for? Description fetches cost a request
        each, so screen on title. The old rule list stays as a safety net so
        switching rankers never shrinks what gets crawled."""
        if any(re.search(p, (title or "").lower()) for p in _HARD_NEGATIVE):
            return False
        if any(title_similarity(t, title) >= 0.5 for t in self.targets):
            return True
        return title_prescreen(title)


def matchers() -> list[Matcher]:
    from . import profile as profile_mod

    return [Matcher(profile_mod.load(p["id"])) for p in profile_mod.list_profiles()] or [Matcher(profile_mod.load())]


def prescreen_any(ms: list[Matcher]):
    """Worth storing at all: not a clear no for some profile."""
    return lambda title: any(m.screen(title) != "no" for m in ms)


def describe_any(ms: list[Matcher]):
    """Worth a description request now: a clear yes for some profile."""
    return lambda title: any(m.screen(title) == "yes" for m in ms)


# Seniority from the title. Order matters: "Senior Manager" is a manager,
# "Staff Engineer" is staff; an unmarked title is mid level.
_LEVELS = [
    ("intern", re.compile(r"\b(intern|internship|co-?op|apprentice)\b", re.I)),
    ("manager", re.compile(r"\b(manager|director|head of|vp|vice president|chief)\b", re.I)),
    ("staff", re.compile(r"\b(staff|principal|distinguished|architect|lead|fellow)\b", re.I)),
    ("senior", re.compile(r"\b(senior|sr\.?|iii|iv)\b", re.I)),
    ("entry", re.compile(r"\b(new grad|graduate|entry|junior|jr\.?|associate|early career)\b|\b(engineer|developer|scientist|analyst) i\b(?! ?i)", re.I)),
]
LEVELS = [k for k, _ in _LEVELS] + ["mid"]


def job_level(title: str) -> str:
    for name, pat in _LEVELS:
        if pat.search(title or ""):
            return name
    return "mid"
