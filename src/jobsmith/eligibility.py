"""Which postings rule the user out, from their own work-authorization answers.

At crawl time each description is checked for hard restrictions
(`relevance.disqualify`): "we do not sponsor visas", "must be a US citizen",
"active clearance required". Whether that matters depends on who is looking:

- someone who needs visa sponsorship can't take a no-sponsorship job, nor any
  job restricted by citizenship;
- someone on a temporary visa basis (OPT, H-1B...) can't take a citizens-only,
  "citizens or permanent residents" (ITAR "U.S. person") or clearance job;
- a green-card holder can take a "citizens or permanent residents" job, but not
  a citizens-only or clearance one;
- a US citizen can apply to all of them.

So the restriction is stored on the posting, and hidden only for a user it
actually excludes. The answers come from onboarding (`requires_sponsorship`,
`authorization_basis`), the same ones the agent puts on application forms.
"""

from __future__ import annotations

from sqlalchemy import and_, or_, true

from .db import Job

SPONSORSHIP = {"explicitly no sponsorship", "no sponsorship"}
CITIZENS = {"US citizens only", "clearance required"}
# Citizens, permanent residents, refugees and asylees (ITAR's "U.S. person").
US_PERSONS = {"US citizens or permanent residents only"}
# Kept for older callers.
CITIZENSHIP = CITIZENS | US_PERSONS
# Authorization bases that are temporary visa status: not a US person.
_VISA_BASES = {"opt", "stem_opt", "cpt", "h1b", "h4_ead"}


def answers() -> dict:
    from . import profile as profile_mod

    return profile_mod.candidate().get("application_answers") or {}


def needs_sponsorship(a: dict | None = None) -> bool:
    a = answers() if a is None else a
    return a.get("requires_sponsorship") is True


def blocked_reasons(a: dict | None = None) -> set[str]:
    """Restriction reasons that exclude this user."""
    a = answers() if a is None else a
    basis = a.get("authorization_basis") or ""
    if needs_sponsorship(a):
        return SPONSORSHIP | CITIZENS | US_PERSONS
    if basis in _VISA_BASES:
        return CITIZENS | US_PERSONS
    if basis and basis != "us_citizen":
        # A green-card holder is a US person but not a citizen; "other" is
        # treated the same, since it is not a temporary visa basis we know.
        return set(CITIZENS)
    return set()


def eligible(a: dict | None = None):
    """SQL condition: the posting doesn't rule this user out."""
    blocked = blocked_reasons(a)
    if not blocked:
        return true()
    # `disqualified` holds every restriction, "; "-joined.
    return or_(Job.disqualified.is_(None), and_(*[~Job.disqualified.contains(r) for r in sorted(blocked)]))


def excluding_signals(signals: list[str] | None, blocked: set[str]) -> list[str]:
    """Which of a posting's signal codes rule out a user with `blocked`."""
    from .relevance import RESTRICTION_REASON

    return [c for c in signals or [] if RESTRICTION_REASON.get(c) in blocked]


def excludes(reason: str | None, a: dict | None = None) -> bool:
    return bool(reason) and any(r in reason for r in blocked_reasons(a))
