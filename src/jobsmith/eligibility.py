"""Which postings rule the user out, from their own work-authorization answers.

At crawl time each description is checked for hard restrictions
(`relevance.disqualify`): "we do not sponsor visas", "must be a US citizen",
"active clearance required". Whether that matters depends on who is looking:

- someone who needs visa sponsorship can't take a no-sponsorship job;
- someone who isn't a US citizen can't take a citizens-only or clearance job;
- everyone else can apply to all of them.

So the restriction is stored on the posting, and hidden only for a user it
actually excludes. The answers come from onboarding (`requires_sponsorship`,
`authorization_basis`), the same ones the agent puts on application forms.
"""

from __future__ import annotations

from sqlalchemy import and_, or_, true

from .db import Job

SPONSORSHIP = {"explicitly no sponsorship", "no sponsorship"}
CITIZENSHIP = {"US citizens only", "clearance required"}


def answers() -> dict:
    from . import profile as profile_mod

    return profile_mod.candidate().get("application_answers") or {}


def needs_sponsorship(a: dict | None = None) -> bool:
    a = answers() if a is None else a
    return a.get("requires_sponsorship") is True


def blocked_reasons(a: dict | None = None) -> set[str]:
    """Restriction reasons that exclude this user."""
    a = answers() if a is None else a
    blocked: set[str] = set()
    if needs_sponsorship(a):
        blocked |= SPONSORSHIP | CITIZENSHIP
    elif a.get("authorization_basis") and a["authorization_basis"] != "us_citizen":
        # A green-card holder or other non-citizen: citizens-only and
        # clearance roles still exclude them. With no basis given, show them.
        blocked |= CITIZENSHIP
    return blocked


def eligible(a: dict | None = None):
    """SQL condition: the posting doesn't rule this user out."""
    blocked = blocked_reasons(a)
    if not blocked:
        return true()
    # `disqualified` holds every restriction, "; "-joined.
    return or_(Job.disqualified.is_(None), and_(*[~Job.disqualified.contains(r) for r in sorted(blocked)]))


def excludes(reason: str | None, a: dict | None = None) -> bool:
    return bool(reason) and any(r in reason for r in blocked_reasons(a))
