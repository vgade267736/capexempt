"""Cover letters grounded in the fact bank, rendered to PDF.

Same truthfulness rule as resume tailoring: the model may only draw on facts
the candidate actually has, and must name the fact ids it used. It is
prompt-level for prose, so one cheap check runs in Python as well: any sentence
carrying a number that appears in none of the cited facts is dropped. A
fabricated metric is the most damaging thing a cover letter can contain.

PDF rendering goes through the Chromium that autofill already ships with
(page.pdf), so there's no extra document toolchain.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

from . import llm, memories
from .profile import Profile

OUT = Path(__file__).resolve().parents[2] / "out"

_SCHEMA = {
    "type": "object",
    "properties": {
        "paragraphs": {"type": "array", "items": {"type": "string"}},
        "fact_ids_used": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["paragraphs", "fact_ids_used"],
    "additionalProperties": False,
}

_SYSTEM = """You write a concise cover letter (3 short paragraphs, under 250 words \
total) for a candidate applying to a specific job.

Hard rules:
- Use ONLY experience, tools and results stated in the candidate facts. List every \
fact id you drew on in fact_ids_used.
- Never invent employers, titles, numbers, dates, degrees or certifications. Never \
state a total years-of-experience figure.
- No greeting line, no sign-off, no contact details and no placeholders like [NAME]: \
those are added around your paragraphs.
- Plain, specific, first person. Mirror the job's language where the facts support it."""

_NUM = re.compile(r"\d[\d,.]*%?")


def _facts_text(prof: Profile) -> str:
    return "\n".join(
        f"[{f.id}] {f.text}" + (f" ({f.role_title}, {f.role_org})" if f.role_org else "") for f in prof.facts
    )


def _supported(sentence: str, evidence: str) -> bool:
    return all(n.rstrip(".,") in evidence for n in _NUM.findall(sentence))


def generate(prof: Profile, title: str, company: str, description: str | None) -> str:
    user = (
        f"JOB: {title} at {company}\n{(description or '')[:5000]}\n\n"
        f"CANDIDATE FACTS:\n{_facts_text(prof)}\n\n"
        f"SKILLS: {prof.skills}"
    )
    prefs = (prof.raw.get("cover_letter_prefs") or {})
    system = _SYSTEM + memories.instructions("cover_letters")
    if (prefs.get("instructions") or "").strip():
        system += "\n\nThe candidate's notes for every cover letter:\n" + prefs["instructions"].strip()[:1500]
    if (prefs.get("sample") or "").strip():
        # A letter they wrote themselves: match its voice, not its claims.
        system += ("\n\nA cover letter the candidate wrote, for tone and voice only (do not copy claims from it "
                   "that the facts don't support):\n" + prefs["sample"].strip()[:3000])
    data = llm.complete_json(system, user, _SCHEMA, max_tokens=2000, thinking=False)
    used = {f.id: f for f in prof.facts if f.id in set(data.get("fact_ids_used") or [])}
    evidence = " ".join(f.text for f in used.values()) or " ".join(f.text for f in prof.facts)
    paragraphs = []
    for p in data.get("paragraphs") or []:
        sentences = re.split(r"(?<=[.!?])\s+", p.strip())
        kept = [s for s in sentences if s and _supported(s, evidence) and "[" not in s]
        if kept:
            paragraphs.append(" ".join(kept))
    if not paragraphs:
        raise RuntimeError("the model returned no usable cover letter text")
    return "\n\n".join(paragraphs)


def compose(prof: Profile, body: str, company: str, email: str | None = None) -> str:
    """The full letter: greeting, the generated body, sign-off with contact."""
    c = prof.contact or {}
    name = c.get("name") or ""
    # Not "Dear Mongodb, INC.": employer names come from legal filings, with
    # their suffixes and casing, so the greeting stays generic.
    return f"Dear Hiring Team,\n\n{body}\n\nSincerely,\n{name}"


def render_pdf(prof: Profile, letter: str, slug: str, email: str | None = None) -> Path:
    from playwright.sync_api import sync_playwright

    c = prof.contact or {}
    contact = " · ".join(x for x in [email or c.get("email"), c.get("phone"), c.get("location"), c.get("linkedin")] if x)
    paras = "".join(f"<p>{html.escape(p)}</p>" for p in letter.split("\n\n"))
    doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
      body {{ font: 11pt/1.5 Georgia, 'Times New Roman', serif; color: #111; margin: 0; }}
      h1 {{ font-size: 16pt; margin: 0 0 2pt; }} .c {{ color: #444; font-size: 9.5pt; margin-bottom: 18pt; }}
      p {{ margin: 0 0 10pt; white-space: pre-line; }}
    </style></head><body><h1>{html.escape(c.get('name') or '')}</h1><div class="c">{html.escape(contact)}</div>{paras}</body></html>"""
    out = OUT / slug
    out.mkdir(parents=True, exist_ok=True)
    path = out / "cover-letter.pdf"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(args=["--no-sandbox"])
        page = browser.new_page()
        page.set_content(doc)
        page.pdf(path=str(path), format="Letter", margin={"top": "0.9in", "bottom": "0.9in", "left": "1in", "right": "1in"})
        browser.close()
    return path
