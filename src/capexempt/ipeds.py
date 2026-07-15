"""Import the full US higher-education directory from IPEDS.

Ellis only lists employers it flagged as cap-exempt from LCA filings, so it
misses any accredited institution that hasn't sponsored much — and it structurally
under-covers universities. IPEDS (the federal higher-ed directory, via the
keyless Urban Institute API) is the authoritative complete list.

We keep only **public and private-nonprofit degree-granting** institutions:
those are "institutions of higher education" under the Higher Education Act, and
therefore cap-exempt under 8 CFR 214.2(h)(8)(iii)(F)(1). For-profit colleges are
excluded — they are not cap-exempt on the higher-ed prong.

New institutions (not already in the registry from Ellis) are added with
`source="ipeds"`, high exemption confidence, and `lca_count=None` — honestly
flagged as "cap-exempt by status, no sponsorship history on record" so they rank
below proven sponsors.
"""

from __future__ import annotations

import re

import httpx

from .db import Employer, session
from .registry import norm

# Urban Institute IPEDS directory (keyless). Latest year with full coverage.
YEAR = 2022
URL = f"https://educationdata.urban.org/api/v1/college-university/ipeds/directory/{YEAR}/"

# US state + DC + PR FIPS codes.
FIPS = [1, 2, 4, 5, 6, 8, 9, 10, 11, 12, 13, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24,
        25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 44,
        45, 46, 47, 48, 49, 50, 51, 53, 54, 55, 56, 72]

# inst_control: 1 = public, 2 = private nonprofit, 3 = private for-profit.
CAP_EXEMPT_CONTROL = {1, 2}
# offering_highest_level >= 3 means associate's degree or higher (degree-granting).
MIN_LEVEL = 3


def slugify(name: str, state: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:110]
    return f"{base}-{state.lower()}" if state else base


def _fetch_state(fips: int, client: httpx.Client) -> list[dict]:
    out, url = [], f"{URL}?fips={fips}"
    while url:
        r = client.get(url, timeout=40)
        r.raise_for_status()
        payload = r.json()
        out.extend(payload.get("results", []))
        url = payload.get("next")
    return out


def import_all() -> tuple[int, int, int]:
    """Add missing higher-ed institutions. Returns (added, matched_existing, skipped)."""
    added = matched = skipped = 0

    with session() as s:
        # Dedupe against everything already in the registry, keyed by
        # (normalized name, state) so same-named colleges in different states
        # stay distinct.
        existing = {(norm(e.name), (e.state or "").upper()) for e in s.query(Employer).all()}
        by_slug = {e.slug for e in s.query(Employer).all()}

        with httpx.Client(headers={"User-Agent": "capexempt/0.1"}) as client:
            for fips in FIPS:
                try:
                    rows = _fetch_state(fips, client)
                except httpx.HTTPError:
                    continue

                for r in rows:
                    if r.get("inst_control") not in CAP_EXEMPT_CONTROL:
                        skipped += 1
                        continue
                    if (r.get("offering_highest_level") or 0) < MIN_LEVEL:
                        skipped += 1
                        continue
                    name = (r.get("inst_name") or "").strip()
                    state = (r.get("state_abbr") or "").upper()
                    if not name:
                        continue

                    key = (norm(name), state)
                    if key in existing:
                        matched += 1
                        continue

                    slug = slugify(name, state)
                    if slug in by_slug:
                        slug = f"{slug}-{r.get('unitid')}"
                    control = r.get("inst_control")
                    emp = Employer(
                        slug=slug, name=name, state=state, city=r.get("city"),
                        exempt_category="higher_ed",
                        # Public institutions are unambiguous; private-nonprofit a
                        # touch lower since a few edge cases aren't HEA-qualifying.
                        exempt_confidence=0.95 if control == 1 else 0.9,
                        exempt_evidence=[
                            "IPEDS federal higher-ed directory",
                            f"{'public' if control == 1 else 'private nonprofit'} degree-granting institution",
                            "institution of higher education per HEA 101(a) -> cap-exempt",
                        ],
                        source="ipeds",
                        lca_count=None,   # no sponsorship history on record
                    )
                    s.add(emp)
                    existing.add(key)
                    by_slug.add(slug)
                    added += 1
                s.commit()

    return added, matched, skipped
