"""Import H-1B sponsors from the Department of Labor's LCA disclosure data.

Every H-1B petition starts with a Labor Condition Application, and OFLC
publishes all of them quarterly as public-domain spreadsheets
(`LCA_Disclosure_Data_FY2026_Q1.xlsx` and so on, on dol.gov's OFLC
"Performance Data" page). One row per application: employer, NAICS code,
status, visa class, wage. Aggregated per employer, that is the registry: who
sponsors, how much, at what pay, and in which industry.

dol.gov refuses automated clients (its CDN answers this tool with "Access
Denied", robots.txt included), so the file is downloaded in a browser and
passed in: `jobsmith import-lca ~/Downloads/LCA_Disclosure_Data_FY2026_Q1.xlsx`.
Several quarters can be passed at once; they are summed.

Cap-exempt status is never in the data: it is decided per petition by USCIS.
It is inferred here from the six-digit NAICS code *and* the employer's name,
and lands as evidence with a confidence, like every other classification. The
code alone is not enough without a pre-filtered list: NAICS 5417 ("scientific
research and development") is mostly for-profit firms, and 622 (hospitals) is
exempt only when the hospital is affiliated with a university.
"""

from __future__ import annotations

import csv
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path

from .db import Employer, session
from .profile import slugify
from .registry import norm

# Column names as OFLC publishes them (FY2020 onward), with the older or
# variant spellings seen in other years.
COLUMNS = {
    "name": ["EMPLOYER_NAME", "EMPLOYER_BUSINESS_NAME"],
    "city": ["EMPLOYER_CITY"],
    "state": ["EMPLOYER_STATE"],
    "naics": ["NAICS_CODE", "EMPLOYER_NAICS_CODE"],
    "status": ["CASE_STATUS"],
    "visa": ["VISA_CLASS"],
    "wage": ["WAGE_RATE_OF_PAY_FROM", "WAGE_RATE_OF_PAY"],
    "unit": ["WAGE_UNIT_OF_PAY"],
    "fein": ["EMPLOYER_FEIN"],
}
REQUIRED = ("name", "status", "visa")
PER_YEAR = {"hour": 2080, "week": 52, "bi-weekly": 26, "biweekly": 26, "month": 12, "year": 1}

_EXEMPT = {"higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research"}
_HIGHER_ED_NAME = re.compile(r"\b(university|college|polytechnic|institute of technology|school of medicine)\b", re.I)
_RESEARCH_NAME = re.compile(r"\b(institute|laborator(y|ies)|research (center|centre|foundation|council)|foundation|observatory)\b", re.I)
_ACADEMIC_HOSPITAL = re.compile(r"\b(university|academic|college|school of medicine|medical (center|school))\b", re.I)
_FOR_PROFIT = re.compile(r"\b(inc|llc|l\.l\.c|corp|corporation|ltd|limited|plc|lp|llp|pllc|pc|p\.c)\b\.?", re.I)


def classify(name: str, naics: str | None) -> tuple[str, float, str]:
    """(category, confidence, reason) for one employer."""
    n = naics or ""
    for_profit = bool(_FOR_PROFIT.search(name))
    if n.startswith(("6113", "6112")) or (_HIGHER_ED_NAME.search(name) and n.startswith("61") and not for_profit):
        conf = 0.95 if n.startswith("6113") and _HIGHER_ED_NAME.search(name) else 0.85
        return "higher_ed", conf, f"NAICS {n or '?'} and name read as a college or university"
    if n.startswith("6111"):
        return "cap_subject", 0.7, f"NAICS {n}: K-12 schools are not cap-exempt"
    if n.startswith("622") and _ACADEMIC_HOSPITAL.search(name) and not for_profit:
        return "affiliated_nonprofit", 0.6, f"NAICS {n}: hospital whose name suggests a university affiliation (verify)"
    if n.startswith("5417") and _RESEARCH_NAME.search(name) and not for_profit:
        return "nonprofit_research", 0.6, f"NAICS {n}: research organization, not a company by name (verify nonprofit status)"
    if n.startswith("92") and not for_profit:
        return "gov_research", 0.6, f"NAICS {n}: public administration"
    return "cap_subject", 0.75, f"NAICS {n or '?'}: no cap-exempt signal"


def _cell(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _rows(path: Path) -> Iterator[dict[str, str]]:
    """Rows as {COLUMN: text}, streaming (a year of LCAs is ~600k rows)."""
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            it = wb.worksheets[0].iter_rows(values_only=True)
            header = [_cell(h).upper() for h in next(it)]
            for values in it:
                yield {h: _cell(v) for h, v in zip(header, values) if h}
        finally:
            wb.close()
    else:
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
            for row in csv.DictReader(fh):
                yield {(k or "").strip().upper(): (v or "").strip() for k, v in row.items()}


def _resolve_columns(sample: dict[str, str], path: Path) -> dict[str, str]:
    found = {}
    for key, names in COLUMNS.items():
        hit = next((c for c in names if c in sample), None)
        if hit:
            found[key] = hit
    missing = [k for k in REQUIRED if k not in found]
    if missing:
        raise ValueError(f"{path.name}: not an LCA disclosure file (no {', '.join(COLUMNS[m][0] for m in missing)} column). "
                         f"Columns seen: {', '.join(list(sample)[:12])}…")
    return found


def _annual(wage: str, unit: str) -> float | None:
    try:
        w = float(re.sub(r"[^0-9.]", "", wage))
    except ValueError:
        return None
    mult = PER_YEAR.get(unit.strip().lower())
    if not mult or w <= 0:
        return None
    a = w * mult
    return a if 15_000 <= a <= 2_000_000 else None  # drop unit typos ($120,000 "per hour")


def aggregate(paths: list[Path]) -> dict[str, dict]:
    """Per-employer totals across the given files, keyed by normalized name."""
    agg: dict[str, dict] = defaultdict(lambda: {"names": Counter(), "cities": Counter(), "states": Counter(),
                                                "naics": Counter(), "feins": Counter(), "filed": 0,
                                                "certified": 0, "wages": []})
    for path in paths:
        cols = None
        for row in _rows(path):
            if cols is None:
                cols = _resolve_columns(row, path)
            if "H-1B" not in row.get(cols["visa"], "").upper().replace("H1B", "H-1B"):
                continue  # E-3 and H-1B1 share the form
            name = row.get(cols["name"], "")
            key = norm(name)
            if not key:
                continue
            a = agg[key]
            a["names"][name] += 1
            a["filed"] += 1
            status = row.get(cols["status"], "").lower()
            if not status.startswith("certified"):
                continue
            a["certified"] += 1
            for field, bucket in (("city", "cities"), ("state", "states"), ("naics", "naics"), ("fein", "feins")):
                if field in cols and row.get(cols[field]):
                    a[bucket][row[cols[field]]] += 1
            if "wage" in cols and "unit" in cols:
                annual = _annual(row.get(cols["wage"], ""), row.get(cols["unit"], ""))
                if annual:
                    a["wages"].append(annual)
    return agg


_SMALL = {"of", "and", "the", "for", "at", "in", "on", "de", "la", "del", "a", "an", "to", "by"}
_UPPER = {"LLC", "LP", "LLP", "PLLC", "PC", "USA", "US", "NA", "II", "III", "IV", "IT", "AI", "UK", "NY", "MD", "HQ"}
_TITLE = {"INC", "CO", "CORP", "LTD"}


def _word(w: str, first: bool) -> str:
    core = re.sub(r"[^A-Za-z]", "", w)
    if core.lower() in _SMALL:
        return w.capitalize() if first else w.lower()
    if core in _UPPER or (2 <= len(core) <= 4 and core.isupper() and core not in _TITLE
                          and not re.search(r"[AEIOUY]{2}|[AEIOU][^AEIOU][AEIOU]", core)):
        return w  # an acronym: HCA, IBM, MITRE-style short forms stay upper
    return w[:1].upper() + w[1:].lower()


def _display_name(names: Counter) -> str:
    # OFLC data is mostly upper case; prefer a mixed-case spelling when an
    # employer filed under one, else title-case the commonest while keeping
    # acronyms (HCA, LLC) upper.
    mixed = [n for n, _ in names.most_common() if n != n.upper()]
    if mixed:
        return mixed[0]
    words = names.most_common(1)[0][0].split()
    return " ".join(_word(w, i == 0) for i, w in enumerate(words))


def import_files(paths: list[Path], top: int = 3000, label: str | None = None) -> dict:
    """Upsert employers from LCA disclosure files: the `top` heaviest sponsors
    plus every employer classified cap-exempt, however small. Returns counts."""
    label = label or ", ".join(p.stem.replace("LCA_Disclosure_Data_", "") for p in paths)
    agg = aggregate(paths)
    ranked = sorted(agg.items(), key=lambda kv: kv[1]["certified"], reverse=True)
    added = updated = skipped = 0
    by_category: Counter = Counter()
    with session() as s:
        existing = {norm(e.name): e for e in s.query(Employer).all()}
        slugs = {e.slug for e in existing.values()}
        for rank, (key, a) in enumerate(ranked):
            if not a["certified"]:
                continue
            name = _display_name(a["names"])
            naics = a["naics"].most_common(1)[0][0] if a["naics"] else None
            category, confidence, reason = classify(name, naics)
            emp = existing.get(key)
            if emp is None and rank >= top and category not in _EXEMPT:
                skipped += 1
                continue
            evidence = [f"DOL LCA disclosure ({label}): {a['certified']} certified H-1B LCAs of {a['filed']} filed",
                        f"classified {category}: {reason}"]
            if emp is None:
                slug = base = slugify(name)[:110] or f"employer-{rank}"
                i = 2
                while slug in slugs:
                    slug, i = f"{base}-{i}", i + 1
                slugs.add(slug)
                emp = Employer(slug=slug, name=name, source="dol-lca", exempt_category=category,
                               exempt_confidence=confidence, exempt_evidence=evidence)
                s.add(emp)
                existing[key] = emp
                added += 1
            else:
                updated += 1
                # A curated or better-supported classification stands; the new
                # reading is added to the trail either way.
                if emp.exempt_category in (None, "unknown") or (
                        emp.source == "dol-lca" and confidence >= (emp.exempt_confidence or 0)):
                    emp.exempt_category, emp.exempt_confidence = category, confidence
                trail = [e for e in (emp.exempt_evidence or []) if not e.startswith(("DOL LCA disclosure", "classified "))]
                emp.exempt_evidence = trail + evidence
            emp.city = (a["cities"].most_common(1)[0][0].title() if a["cities"] else None) or emp.city
            emp.state = (a["states"].most_common(1)[0][0][:2].upper() if a["states"] else None) or emp.state
            emp.naics = naics or emp.naics
            emp.fein = (a["feins"].most_common(1)[0][0] if a["feins"] else None) or emp.fein
            emp.lca_count = a["certified"]
            emp.lca_cert_rate = round(a["certified"] / a["filed"], 3) if a["filed"] else None
            emp.lca_median_wage = int(statistics.median(a["wages"])) if a["wages"] else emp.lca_median_wage
            by_category[emp.exempt_category] += 1
        s.commit()
    return {"employers_in_files": len(agg), "added": added, "updated": updated,
            "skipped_small_cap_subject": skipped, "by_category": dict(by_category)}
