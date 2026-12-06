"""Strip direct identifiers from anything sent to a hosted LLM provider.

Tailoring inherently ships the user's own experience to a third party — that is
the feature, and with OpenRouter selected it reaches a vendor behind OpenRouter
too. What none of it needs is the identifiers that turn that experience into a
named person: email, phone, street address, profile URLs, and the candidate's
own name. Those are removed at the single choke point in `llm.complete_json`,
so a new call site cannot leak them by forgetting to opt in.

Redaction is one-way and applies only to the outbound prompt — the local profile
keeps the real values, and the model is never asked to echo them back. That is
why `resume_import` recovers contact details from the uploaded file with
`contact_from_text` (regex, on this machine) instead of having the model extract
them.

Patterns are deliberately conservative about numbers: a résumé metric like
"reduced p99 by 450 ms" or "served 50000 users" must survive, so a phone needs
real separators and a ZIP is only recognized next to a state abbreviation.
"""

from __future__ import annotations

import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Separators (or parens) are required: a bare 10-digit run is more likely a
# metric than a phone number, and destroying metrics breaks fact validation.
PHONE = re.compile(r"(?:\+?\d{1,2}[\s.-]\s?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}\b")
URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
# Bare profile handles that carry no scheme, e.g. "linkedin.com/in/someone".
HANDLE = re.compile(r"\b(?:linkedin\.com/in|github\.com|gitlab\.com|x\.com|twitter\.com)/[\w./-]+", re.I)
# The house number may carry a letter suffix ("221B"), and a trailing unit
# ("Apt 4", "Suite 200") belongs to the address, not the next sentence. Anchored
# to a line start or a "|"/bullet separator because a résumé's address sits in
# the header block, never mid-sentence — unanchored, this swallowed real metrics
# like "Migrated 1500 Baker Street records".
STREET = re.compile(
    r"(?m)(^[ \t]*|[|•·][ \t]*)"
    r"(\d{1,6}[A-Za-z]?\s+(?:[A-Za-z0-9.'#-]+\s+){0,4}"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|"
    r"Terrace|Ter|Place|Pl|Circle|Cir|Highway|Hwy)\b\.?"
    r"(?:,?[ \t]*(?:Suite|Ste|Apt|Unit|#)[ \t]*[\w-]+)?)",
    re.I,
)
ZIP = re.compile(r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b")


def scrub(text: str | None, names: list[str] | None = None) -> str:
    """Replace direct identifiers with typed placeholders. Idempotent, so it is
    safe to run at a call site and again at the choke point."""
    t = text or ""
    t = EMAIL.sub("[EMAIL]", t)
    t = URL.sub("[URL]", t)
    t = HANDLE.sub("[URL]", t)
    t = PHONE.sub("[PHONE]", t)
    t = STREET.sub(lambda m: m.group(1) + "[ADDRESS]", t)
    t = ZIP.sub("[ZIP]", t)
    for name in _name_variants(names):
        t = re.sub(rf"\b{re.escape(name)}\b", "[NAME]", t, flags=re.I)
    return t


def _name_variants(names: list[str] | None) -> list[str]:
    """Full names first, then their parts, so "Ada Lovelace" collapses to one
    placeholder rather than two. Parts under three characters are skipped —
    initials and short particles ("de", "Jr") match far too much prose."""
    out: list[str] = []
    for raw in names or []:
        full = " ".join((raw or "").split())
        if len(full) < 3:
            continue
        out.append(full)
        out.extend(p for p in full.split() if len(p) >= 3)
    return sorted(set(out), key=len, reverse=True)


def profile_names() -> list[str]:
    """The saved profile's name, if there is one. Best-effort: a missing or
    unreadable profile must never block an LLM call, only reduce what we can
    redact by name (patterns still apply)."""
    try:
        from . import profile as profile_mod

        name = (profile_mod.load().contact or {}).get("name")
        return [name] if name else []
    except Exception:
        return []


# --- Local contact extraction (never leaves this machine) --------------------

# `[^\S\n]` rather than `\s` so a city can't be glued to the name on the line
# above ("Ada Lovelace\nUtica, NY" must yield "Utica, NY").
_LOC = re.compile(r"\b([A-Z][A-Za-z.'-]+(?:[^\S\n]+[A-Z][A-Za-z.'-]+){0,2}),[^\S\n]*([A-Z]{2})\b")


def contact_from_text(text: str) -> dict:
    """Parse a résumé's contact block locally, so the model never sees it.

    Regex beats the model here anyway: emails, phone numbers and profile URLs
    have rigid shapes, and the name is essentially always the first non-empty
    line of a résumé."""
    t = text or ""
    urls = [u.rstrip(".,);") for u in URL.findall(t)] + HANDLE.findall(t)
    linkedin = next((u for u in urls if "linkedin.com" in u.lower()), "")
    github = next((u for u in urls if "github.com" in u.lower()), "")
    website = next(
        (u for u in urls if not any(s in u.lower() for s in ("linkedin.com", "github.com", "mailto:"))),
        "",
    )

    email = EMAIL.search(t)
    phone = PHONE.search(t)
    loc = _LOC.search(t)

    return {
        "name": _leading_name(t),
        "email": email.group(0) if email else "",
        "phone": phone.group(0).strip() if phone else "",
        "location": f"{loc.group(1)}, {loc.group(2)}" if loc else "",
        "linkedin": linkedin,
        "github": github,
        "website": website,
    }


def _leading_name(text: str) -> str:
    """The first line that reads like a person's name. Résumés put it at the
    top; anything with an @, a digit, or more than four words is a header or a
    contact line, not a name."""
    for line in (text or "").splitlines()[:12]:
        s = line.strip(" \t|·•-—")
        if not s or "@" in s or any(c.isdigit() for c in s):
            continue
        words = s.split()
        if 1 < len(words) <= 4 and all(w[:1].isalpha() for w in words):
            return s
    return ""
