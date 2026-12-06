"""Offline (city, state) -> (lat, lng) geocoding for the map.

Employers carry a city and a state but no coordinates, so the map used to drop
every one of them on its state's centroid — a hundred universities piled on the
middle of California. This resolves each to its actual city using
geonamescache's bundled US cities dataset (no network, no rate limits).

Names collide (there are dozens of "Springfield"s), so within a state we keep
the most-populous match, which is almost always the one a university sits in.
"""

from __future__ import annotations

import re

_INDEX: dict[tuple[str, str], tuple[float, float]] = {}

# US territories geonames files under their own country code, but our employers
# carry the territory as their "state" (PR, VI, ...), so treat them as states.
_TERRITORIES = {"PR", "VI", "GU", "AS", "MP"}
_ABBREV = {"st": "saint", "ste": "sainte", "ft": "fort", "mt": "mount"}


def _norm(name: str) -> str:
    n = name.lower().strip()
    n = re.sub(r"^(the|city|town|township|village|borough) of ", "", n)
    n = re.sub(r"^the ", "", n)
    # Punctuation -> space (so "Winston-Salem" == "Winston Salem"), then expand
    # the common abbreviations that split "St. Paul" from "Saint Paul".
    n = re.sub(r"[^a-z0-9]+", " ", n)
    words = [_ABBREV.get(w, w) for w in n.split()]
    if words and words[-1] == "city" and len(words) > 1:
        words = words[:-1]  # "New York City" -> "New York"
    return " ".join(words).strip()


def _build() -> None:
    if _INDEX:
        return
    from geonamescache import GeonamesCache

    gc = GeonamesCache()
    best_pop: dict[tuple[str, str], int] = {}
    for c in gc.get_cities().values():
        cc = c.get("countrycode")
        if cc == "US":
            state = (c.get("admin1code") or "").strip().upper()
        elif cc in _TERRITORIES:
            state = cc  # employer.state is the territory code itself
        else:
            continue
        if len(state) != 2 or not state.isalpha():
            continue
        key = (_norm(c["name"]), state)
        pop = c.get("population") or 0
        if key not in best_pop or pop > best_pop[key]:
            best_pop[key] = pop
            _INDEX[key] = (float(c["latitude"]), float(c["longitude"]))


def geocode(city: str | None, state: str | None) -> tuple[float, float] | None:
    """Return (lat, lng) for a US city+state, or None if not found."""
    if not city or not state:
        return None
    _build()
    return _INDEX.get((_norm(city), state.strip().upper()))
