"""Tailor a resume to a specific job, using the fact bank as a hard constraint.

The model's job is deliberately narrow: from the fact bank, SELECT the most
relevant facts for this posting and REPHRASE each to mirror the job's language.
It returns a `fact_id` for every bullet it writes. Anything whose `fact_id`
isn't a real fact is rejected before it can reach the resume — so the model
cannot fabricate experience, only reword what the user actually did.

Output is RenderCV YAML (github.com/rendercv/rendercv), a maintained
open-source ATS-friendly resume engine, so the PDF parses cleanly in the same
ATS platforms we're applying through.
"""

from __future__ import annotations

import json
import os
import re

from anthropic import Anthropic

from .profile import Profile

MODEL = "claude-opus-4-8"

SELECTION_SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string", "description": "One-line professional headline tuned to the role."},
        "summary": {"type": "string", "description": "2-3 sentence summary. Only claims backed by selected facts."},
        "bullets": {
            "type": "array",
            "description": "Selected, rephrased facts, most relevant first.",
            "items": {
                "type": "object",
                "properties": {
                    "fact_id": {"type": "string", "description": "MUST be an id from the provided fact bank."},
                    "rephrased": {"type": "string", "description": "The fact reworded to mirror the job. Keep every metric verbatim. Add no new claims."},
                },
                "required": ["fact_id", "rephrased"],
                "additionalProperties": False,
            },
        },
        "skills_ordered": {
            "type": "array",
            "items": {"type": "string"},
            "description": "The user's existing skills, reordered so the ones this job names come first. Add nothing new.",
        },
    },
    "required": ["headline", "summary", "bullets", "skills_ordered"],
    "additionalProperties": False,
}


def _fact_bank_text(profile: Profile) -> str:
    lines = []
    for f in profile.facts:
        tag = f",  tags: {', '.join(f.tags)}" if f.tags else ""
        lines.append(f"[{f.id}] ({f.role_title} @ {f.role_org}) {f.text}{tag}")
    flat_skills = [s for group in profile.skills.values() for s in group]
    return "FACT BANK:\n" + "\n".join(lines) + "\n\nSKILLS: " + ", ".join(flat_skills)


def select_facts(profile: Profile, title: str, description: str | None) -> dict:
    """Ask Claude which facts to use and how to phrase them; validate the result."""
    client = Anthropic()  # reads ANTHROPIC_API_KEY / profile from env

    system = (
        "You tailor a candidate's resume to a specific job. You may ONLY use facts "
        "from the provided fact bank. For every bullet you output, give the fact_id "
        "it comes from. Rephrase to mirror the job description's terminology, but never "
        "invent experience, tools, employers, or metrics that aren't in the fact bank. "
        "Preserve every number/metric exactly. Order bullets and skills by relevance to "
        "this specific posting. If a fact is irrelevant, leave it out."
    )
    user = (
        f"{_fact_bank_text(profile)}\n\n"
        f"=== TARGET JOB ===\nTitle: {title}\n\n"
        f"Description:\n{(description or '(no description available)')[:6000]}\n\n"
        "Select and rephrase the most relevant facts for this job."
    )

    resp = client.messages.create(
        model=MODEL,
        max_tokens=4000,
        thinking={"type": "adaptive"},
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"format": {"type": "json_schema", "schema": SELECTION_SCHEMA}},
    )
    text = next(b.text for b in resp.content if b.type == "text")
    data = json.loads(text)
    return validate(profile, data)


def validate(profile: Profile, data: dict) -> dict:
    """Enforce the fact-bank constraint: drop any bullet without a real fact_id,
    and flag any rephrasing that dropped its fact's metric."""
    valid_ids = {f.id for f in profile.facts}
    kept = []
    warnings = []
    for b in data.get("bullets", []):
        fid = b.get("fact_id")
        fact = profile.fact(fid)
        if fact is None or fid not in valid_ids:
            warnings.append(f"dropped bullet with unknown fact_id={fid!r}: {b.get('rephrased','')[:50]}")
            continue
        # If the source fact carried a metric, the rephrasing must still contain it.
        if fact.metric:
            nums = re.findall(r"[\d.]+\s*[%xX]?", fact.metric)
            if nums and not any(n.strip() in b["rephrased"] for n in nums if n.strip()):
                warnings.append(f"fact {fid} metric '{fact.metric}' missing from rephrase; using original")
                b["rephrased"] = fact.text
        b["role_id"] = fact.role_id
        kept.append(b)

    # Keep only skills the user actually listed.
    owned = {s.lower() for group in profile.skills.values() for s in group}
    data["skills_ordered"] = [s for s in data.get("skills_ordered", []) if s.lower() in owned]
    data["bullets"] = kept
    data["_warnings"] = warnings
    return data
