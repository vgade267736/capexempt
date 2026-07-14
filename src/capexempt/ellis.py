"""Import the Ellis cap-exempt employer directory.

ellis.com/visa-sponsors/cap-exempt publishes ~2,350 employers it classifies as
cap-exempt, derived from DOL LCA disclosure data. It's a Next.js app, so every
page embeds the full structured records in __NEXT_DATA__ — no HTML scraping.

This gives us three things the hand-curated seed can't:
  - breadth (2,350 vs ~90)
  - `lca_filings`, i.e. proof the employer actually sponsors
  - `website_domain`, which is what lets us auto-derive ATS tenants

Their classification is still a third party's inference, not a USCIS ruling, so
it lands as evidence with a confidence score like any other source.
"""

from __future__ import annotations

import json
import re
import time

import httpx

from .db import Employer, session

URL = "https://www.ellis.com/visa-sponsors/cap-exempt"
UA = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
}
NEXT_DATA = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', re.S
)

# NAICS -> our 8 CFR 214.2(h)(8)(iii)(F) category. Ellis asserts every employer
# on this list is cap-exempt but doesn't say under which prong; NAICS is the
# best available proxy, and knowing the prong matters because the confidence we
# can attach to each differs a lot.
NAICS_CATEGORY: list[tuple[str, str, float]] = [
    ("6113", "higher_ed", 0.95),            # colleges, universities, professional schools
    ("6112", "higher_ed", 0.9),             # junior colleges
    ("6111", "affiliated_nonprofit", 0.5),  # K-12 — usually NOT exempt; flagged low
    ("622", "affiliated_nonprofit", 0.7),   # hospitals
    ("6215", "affiliated_nonprofit", 0.7),  # medical/diagnostic labs
    ("6216", "affiliated_nonprofit", 0.6),
    ("621", "affiliated_nonprofit", 0.6),   # ambulatory health care
    ("5417", "nonprofit_research", 0.8),    # scientific research & development
    ("5416", "nonprofit_research", 0.55),   # consulting — often for-profit, low confidence
    ("8134", "nonprofit_research", 0.6),    # civic/social orgs
    ("9231", "gov_research", 0.7),          # public admin - education
    ("9271", "gov_research", 0.75),         # space research & technology
    ("92", "gov_research", 0.6),            # other public administration
    ("5415", "nonprofit_research", 0.5),    # computer systems design
    ("5182", "nonprofit_research", 0.45),
]


def classify(naics: str | None) -> tuple[str, float]:
    if naics:
        for prefix, category, confidence in sorted(
            NAICS_CATEGORY, key=lambda x: -len(x[0])
        ):
            if naics.startswith(prefix):
                return category, confidence
    return "unknown", 0.4


def fetch_page(page: int, client: httpx.Client) -> tuple[list[dict], int]:
    r = client.get(URL, params={"page": page} if page > 1 else None, timeout=30)
    r.raise_for_status()
    m = NEXT_DATA.search(r.text)
    if not m:
        raise RuntimeError(f"no __NEXT_DATA__ on page {page}")
    props = json.loads(m.group(1))["props"]["pageProps"]
    return props.get("initialEmployers", []), props.get("initialTotalPages", 1)


def import_all(max_pages: int | None = None, delay: float = 0.4) -> tuple[int, int]:
    """Fetch every page and upsert. Returns (added, updated)."""
    added = updated = 0
    with httpx.Client(headers=UA, follow_redirects=True) as client, session() as s:
        records, total_pages = fetch_page(1, client)
        pages = min(total_pages, max_pages or total_pages)

        for page in range(1, pages + 1):
            if page > 1:
                records, _ = fetch_page(page, client)
                time.sleep(delay)

            for rec in records:
                slug = rec.get("slug")
                if not slug:
                    continue
                emp = s.query(Employer).filter_by(slug=slug).one_or_none()
                if emp is None:
                    emp = Employer(slug=slug)
                    s.add(emp)
                    added += 1
                else:
                    updated += 1

                category, confidence = classify(rec.get("naics_code"))
                emp.name = rec.get("canonical_name") or slug
                emp.state = rec.get("state")
                emp.city = rec.get("city")
                emp.fein = rec.get("fein")
                emp.domain = rec.get("website_domain")
                emp.naics = rec.get("naics_code")
                emp.source = "ellis"
                emp.exempt_category = category
                emp.exempt_confidence = confidence
                emp.lca_count = rec.get("lca_filings")
                emp.lca_median_wage = rec.get("lca_median_wage")
                emp.lca_cert_rate = rec.get("lca_cert_rate")
                emp.exempt_evidence = [
                    "ellis.com cap-exempt directory",
                    f"NAICS {rec.get('naics_code')} -> {category}",
                    f"{rec.get('lca_filings') or 0} LCA filings on record",
                ]
            s.commit()

    return added, updated
