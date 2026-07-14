"""Parse the many `posted_on` formats into a real, sortable timestamp.

Each ATS reports "when posted" differently:
  - Workday:        relative free text — "Posted Today", "Posted Yesterday",
                    "Posted 4 Days Ago", "Posted 30+ Days Ago"
  - SmartRecruiters/Greenhouse: an ISO 8601 datetime string
  - Lever:          epoch milliseconds as a string

Relative strings are resolved against the crawl time (`reference`), so the
result is approximate — but good enough to sort newest-first, which is all the
feed needs. "30+ Days Ago" is treated as exactly 30 days so those postings sort
below anything with a finite age.
"""

from __future__ import annotations

import datetime as dt
import re

RELATIVE = re.compile(r"posted\s+(?:(today)|(yesterday)|(\d+)\+?\s+days?\s+ago)", re.I)


def parse_posted(posted_on: str | None, reference: dt.datetime) -> dt.datetime | None:
    """Best-effort parse of a posted_on string to a UTC datetime, or None."""
    if not posted_on:
        return None
    s = posted_on.strip()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=dt.timezone.utc)

    # Workday-style relative text.
    m = RELATIVE.search(s)
    if m:
        if m.group(1):        # today
            return reference
        if m.group(2):        # yesterday
            return reference - dt.timedelta(days=1)
        return reference - dt.timedelta(days=int(m.group(3)))

    # Lever: epoch milliseconds.
    if s.isdigit():
        try:
            return dt.datetime.fromtimestamp(int(s) / 1000, tz=dt.timezone.utc)
        except (ValueError, OSError):
            return None

    # ISO 8601 (SmartRecruiters, Greenhouse), tolerating a trailing Z.
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None
