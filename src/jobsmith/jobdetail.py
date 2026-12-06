"""What the job panel shows: the description as safe blocks, and the facts
a reader looks for first, pulled from the posting with patterns (no model
call, so opening a job is instant and free).

Descriptions arrive as plain text from some platforms and HTML from others.
They are never sent to the browser as HTML: other sites' markup rendered in
this app would be a script-injection risk. Instead they become a list of
blocks (heading, paragraph, bullet) of plain text.
"""

from __future__ import annotations

import html
import re

from bs4 import BeautifulSoup

_BULLET = re.compile(r"^\s*(?:[•●▪◦·*\-–]|\d{1,2}[.)])\s+")


def blocks(description: str | None) -> list[dict]:
    """[{"t": "h"|"p"|"li", "text": ...}] for the panel."""
    if not description:
        return []
    raw = _html_blocks(description) if re.search(r"<(?:p|li|ul|h[1-6]|br|div|strong|b)\b", description, re.I) \
        else _text_blocks(description)
    return _tidy(raw)


def _clean(text: str) -> str:
    # Some boards store entities escaped twice ("&amp;nbsp;"), so unescape
    # until stable, then normalise the non-breaking spaces they leave.
    for _ in range(3):
        un = html.unescape(text)
        if un == text:
            break
        text = un
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def _tidy(items: list[dict]) -> list[dict]:
    """Decode entities, collapse a paragraph repeated back to back (Airbnb's
    boilerplate appears twice in one paragraph), drop repeats and empties,
    and treat short lines ending in a colon as headings."""
    out: list[dict] = []
    for b in items:
        text = _clean(b["text"])
        m = re.fullmatch(r"(.{40,}?)\s*\1", text)
        if m:
            text = m.group(1).strip()
        if not text or (out and out[-1]["text"] == text):
            continue
        kind = b["t"]
        if kind == "p" and len(text) < 70 and text.endswith(":"):
            kind, text = "h", text.rstrip(": ")
        out.append({"t": kind, "text": text})
    return out


def _html_blocks(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    for bad in soup(["script", "style", "iframe", "form", "img", "svg"]):
        bad.decompose()
    out: list[dict] = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li"]):
        # Skip containers whose text is emitted by a nested block already.
        if el.name == "p" and el.find_parent("li"):
            continue
        text = re.sub(r"\s+", " ", el.get_text(" ")).strip()
        if not text:
            continue
        kind = "li" if el.name == "li" else "h" if el.name.startswith("h") else "p"
        # A paragraph that is only bold, short, and has no full stop reads as a heading.
        if kind == "p" and len(text) < 70 and not text.endswith(".") and el.find(["b", "strong"]) \
                and len(el.find(["b", "strong"]).get_text(strip=True)) >= len(text) - 2:
            kind = "h"
        out.append({"t": kind, "text": text})
    if not out:
        return _text_blocks(soup.get_text("\n"))
    return out


def _text_blocks(text: str) -> list[dict]:
    out: list[dict] = []
    para: list[str] = []

    def flush():
        if para:
            out.append({"t": "p", "text": " ".join(para)})
            para.clear()

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            flush()
            continue
        if _BULLET.match(line):
            flush()
            out.append({"t": "li", "text": _BULLET.sub("", line)})
        elif len(line) < 60 and (line.endswith(":") or (line.istitle() and not line.endswith("."))):
            flush()
            if line.rstrip(": "):
                out.append({"t": "h", "text": line.rstrip(": ")})
        else:
            para.append(line)
    flush()
    return out


def _plain(description: str | None) -> str:
    if not description:
        return ""
    if "<" in description:
        description = BeautifulSoup(description, "html.parser").get_text(" ")
    return _clean(description)


_YEARS = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:(?:-|–|to)\s*(\d{1,2})\s*\+?\s*)?(?:years?|yrs?)\b(?:\s+of)?"
    r"(?:\s+(?:professional|relevant|related|industry|hands-on|progressive|full-time|work|software|engineering|post-graduate|experience))*",
    re.I)
_DEGREE = [
    ("PhD", r"\b(?:ph\.?\s?d|doctorate|doctoral degree)\b"),
    ("Master's", r"\b(?:master'?s|m\.s\.|msc|m\.eng|mba)\b"),
    ("Bachelor's", r"\b(?:bachelor'?s|b\.s\.|b\.a\.|bsc|undergraduate degree|4-year degree|four-year degree)\b"),
    ("Associate's", r"\bassociate'?s degree\b"),
    ("High school", r"\bhigh school (?:diploma|degree)|\bged\b"),
]
_FIELD = re.compile(r"\b(?:degree|bachelor'?s|master'?s|ph\.?d\.?|b\.s\.|m\.s\.)[^.;]{0,30}?\bin\s+"
                    r"((?:[A-Z][\w&/-]*|or|and|a|related|technical|quantitative|equivalent|field|fields|discipline)"
                    r"(?:[ ,]+(?:[A-Z][\w&/-]*|or|and|a|related|technical|quantitative|equivalent|field|fields|discipline)){0,10})")
_PREFERRED = re.compile(r"\b(?:preferred|nice to have|a plus|bonus|desired|ideally)\b", re.I)


def _sentence(text: str, start: int, end: int) -> str:
    a = max(text.rfind(". ", 0, start), text.rfind(": ", 0, start)) + 1
    b = text.find(". ", end)
    return text[a: b if b != -1 else len(text)]


def facts(title: str, description: str | None, location: str | None, remote: bool) -> dict:
    """Experience, degree, field of study, employment type and workplace."""
    text = _plain(description)
    low = text.lower()
    out: dict = {}

    years = [m for m in _YEARS.finditer(text) if "experience" in _sentence(text, m.start(), m.end()).lower()]
    if years:
        m = min(years, key=lambda m: int(m.group(1)))
        lo, hi = int(m.group(1)), m.group(2)
        if lo <= 30:
            out["experience"] = f"{lo}–{hi} years" if hi else f"{lo}+ years"

    for label, pat in _DEGREE:
        m = re.search(pat, low)
        if m:
            sent = _sentence(text, m.start(), m.end())
            pref = bool(_PREFERRED.search(sent))
            # The lowest degree mentioned is usually the requirement; a higher
            # one is usually "preferred". Report the first required one found
            # from the bottom up.
            out.setdefault("degrees", []).append({"degree": label, "preferred": pref})
    if out.get("degrees"):
        req = [d for d in out["degrees"] if not d["preferred"]]
        base = (req or out["degrees"])[-1]
        out["degree"] = f"{base['degree']} {'preferred' if base['preferred'] else 'required'}"
        m = _FIELD.search(text)
        if m:
            field = m.group(1).strip(" ,")
            # The capture can run into the next sentence when the posting has
            # no full stop ("…or equivalent Eight years"): stop at "equivalent".
            field = re.sub(r"(\bequivalent\b).*$", r"\1", field)
            field = re.sub(r"^(?:a|an)\s+", "", re.sub(r"\s+(?:or|and|a)$", "", field))
            if 3 <= len(field) <= 80:
                out["field"] = field
    out.pop("degrees", None)

    t = f"{title} {low[:3000]}".lower()
    if re.search(r"\bintern(ship)?\b|co-op", title, re.I):
        out["type"] = "Internship"
    elif re.search(r"\bpart[- ]time\b", t):
        out["type"] = "Part-time"
    elif re.search(r"\b(?:contract|contractor|temporary|fixed[- ]term)\b", f"{title}".lower()):
        out["type"] = "Contract"
    elif re.search(r"\bfull[- ]time\b", t):
        out["type"] = "Full-time"

    loc = (location or "").lower()
    if remote or "remote" in loc:
        out["workplace"] = "Remote"
    elif re.search(r"\bhybrid\b", f"{loc} {low}"):
        out["workplace"] = "Hybrid"
    elif re.search(r"\bon-?site\b|\bin[- ]office\b|\bin person\b", f"{loc} {low}"):
        out["workplace"] = "On-site"
    return out
