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

import re

from . import llm, memories
from .profile import Profile

# How each ATS's parser/ranker actually reads a resume, so the tailoring prompt
# can nudge phrasing toward what gets through it. Not exhaustive — just the
# habits that most commonly sink an otherwise-good resume on that platform.
ATS_NOTES = {
    "workday": (
        "Workday's parser is picky about structure: use standard section headers "
        "(Experience, Education, Skills), a single column, and put exact keyword "
        "phrases from the posting (tool names, certifications) verbatim at least "
        "once — its recruiter search matches literal strings, not synonyms."
    ),
    "greenhouse": (
        "Greenhouse leans on recruiter keyword search over the raw text more than "
        "automated ranking — favor natural, readable bullets that still contain the "
        "posting's key terms verbatim so a manual search finds them."
    ),
    "lever": (
        "Lever's parsing is generally reliable but recruiters often skim rather than "
        "search — front-load each bullet with the outcome and keyword, since the "
        "first few words get read even in a fast skim."
    ),
    "smartrecruiters": (
        "SmartRecruiters runs an automated keyword/skill match against the job "
        "requirements — mirror the exact skill names and job title language from "
        "the posting wherever it's truthful to do so."
    ),
    "oracle": (
        "Oracle Recruiting Cloud's parser struggles with tables, columns, and "
        "graphics — keep everything single-column plain text and use conventional "
        "section names; anything it can't parse is simply dropped from search."
    ),
    "icims": (
        "iCIMS scores resumes against the requisition's required/preferred skills "
        "list — make sure every required skill you actually have appears as its "
        "own line item, not just buried in a sentence."
    ),
    "cornerstone": (
        "Cornerstone's ranking model weights exact-phrase matches to the job "
        "title and top listed qualifications heavily — surface the posting's own "
        "qualification language in the bullets and skills list where truthful."
    ),
}
DEFAULT_ATS_NOTE = (
    "Use standard section headers, a single column, and include the posting's "
    "key terms verbatim at least once — most ATS parsers and keyword search "
    "tools reward literal matches over paraphrase."
)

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
        "job_keywords": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "5-15 concrete skills/tools/qualifications an ATS keyword scanner "
                "would look for, in the posting's own wording. This is analysis of "
                "the JOB, independent of the candidate — list what the posting asks "
                "for whether or not the candidate has it."
            ),
        },
    },
    "required": ["headline", "summary", "bullets", "skills_ordered", "job_keywords"],
    "additionalProperties": False,
}


MIRROR_SCHEMA = {
    "type": "object",
    "properties": {
        "bullets": {
            "type": "array",
            "description": "Every bullet given, with its original fact_id.",
            "items": {
                "type": "object",
                "properties": {
                    "fact_id": {"type": "string", "description": "Unchanged from the input bullet."},
                    "rephrased": {"type": "string", "description": "The bullet, reworded only where the posting's phrasing truthfully fits."},
                },
                "required": ["fact_id", "rephrased"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["bullets"],
    "additionalProperties": False,
}


# Models love typographic punctuation — non-breaking hyphens, en/em dashes, smart
# quotes — which look wrong on a resume and, worse, defeat the literal keyword
# match an ATS runs ("infrastructure‑as‑code" with a U+2011 never equals the
# posting's "infrastructure-as-code").
_PUNCT = {
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"', "…": "...", " ": " ",
}
_PUNCT_RE = re.compile("|".join(map(re.escape, _PUNCT)))


def _normalize(text: str) -> str:
    return _PUNCT_RE.sub(lambda m: _PUNCT[m.group()], text or "")


def _fact_bank_text(profile: Profile) -> str:
    lines = []
    for f in profile.facts:
        tag = f",  tags: {', '.join(f.tags)}" if f.tags else ""
        lines.append(f"[{f.id}] ({f.role_title} @ {f.role_org}) {f.text}{tag}")
    flat_skills = [s for group in profile.skills.values() for s in group]
    return "FACT BANK:\n" + "\n".join(lines) + "\n\nSKILLS: " + ", ".join(flat_skills)


def select_facts(
    profile: Profile,
    title: str,
    description: str | None,
    ats: str | None = None,
    mode: str = "grounded",
) -> dict:
    """Ask the configured model which facts to use and how to phrase them, then
    validate the result against the fact bank (provider-independent).

    `mode="grounded"` (default) never leaves the fact bank — every bullet traces
    to real experience. `mode="invent"` additionally drafts bullets for JD
    requirements the fact bank does NOT cover; those are flagged unverified for
    the user to review, since by definition they assert experience we can't
    prove from the profile.
    """
    ats_note = ATS_NOTES.get((ats or "").lower(), DEFAULT_ATS_NOTE)

    system = (
        "You tailor a candidate's resume to a specific job. You may ONLY use facts "
        "from the provided fact bank. For every bullet you output, give the fact_id "
        "it comes from. Rephrase to mirror the job description's terminology, but never "
        "invent experience, tools, employers, or metrics that aren't in the fact bank. "
        "Preserve every number/metric exactly. Order bullets and skills by relevance to "
        "this specific posting. If a fact is irrelevant, leave it out.\n\n"
        "The headline and summary are free text, so they carry a hard rule: they may "
        "reference ONLY skills, tools, and claims that appear in the selected facts or "
        "the candidate's skills list. Never name a technology, certification, or "
        "qualification the candidate doesn't have, even if the posting demands it. Put "
        "keyword mirroring in the bullets and skills list (which are checked against the "
        "fact bank), not in prose you could be tempted to embellish. Do NOT state a "
        "specific total years-of-experience number (e.g. '6 years') — it can't be "
        "verified and a wrong one is disqualifying; describe the scope of the work "
        "instead.\n\n"
        f"This posting is on {ats or 'an unknown'} ATS. {ats_note}"
    ) + memories.instructions("resumes")
    user = (
        f"{_fact_bank_text(profile)}\n\n"
        f"=== TARGET JOB ===\nTitle: {title}\n\n"
        f"Description:\n{(description or '(no description available)')[:6000]}\n\n"
        "Select and rephrase the most relevant facts for this job."
    )

    data = llm.complete_json(system, user, SELECTION_SCHEMA, max_tokens=4000, thinking=True)
    data = validate(profile, data)
    data["ats_match"] = compute_ats_match(data, ats)
    data = _mirror_pass(profile, data, ats)
    if mode == "invent":
        data = _invent_pass(profile, data, title, description, ats)
    return data


def _recoverable(profile: Profile, data: dict) -> list[str]:
    """Posting keywords not yet in the resume text that some *selected* bullet's
    source fact can back word-for-word. These are phrasings we can honestly
    surface — the work is in the fact bank, only the wording differs."""
    text = _resume_text(data)
    bank = {f.id: f for f in profile.facts}
    evidences = [
        f"{fact.text} {' '.join(fact.tags)}".lower()
        for b in data.get("bullets", [])
        if (fact := bank.get(b.get("fact_id")))
    ]
    out = []
    for kw in data.get("job_keywords") or []:
        if not kw or kw.lower() in text:
            continue
        if any(_grounded(kw, ev) for ev in evidences):
            out.append(kw)
    return out


def _mirror_pass(profile: Profile, data: dict, ats: str | None) -> dict:
    """Second pass: reword already-selected bullets into the posting's wording.

    ATS keyword search matches literal strings, so a bullet reading "data
    pipeline validation" scores nothing against a posting asking for "ETL data
    pipelines" even when it describes the same work. This pass can only re-word
    facts the first pass already chose — it cannot introduce a new `fact_id`,
    and `validate` re-checks every id and metric afterwards — so a higher match
    score can never smuggle in experience the candidate doesn't have.

    The rewrite is kept only if it measurably beats the first pass; a model that
    drops bullets or fails to help leaves the original resume untouched.
    """
    targets = _recoverable(profile, data)
    if not targets:
        return data

    before = data["ats_match"].get("score")
    try:
        mirrored = _mirror_keywords(profile, data, targets)
    except Exception as exc:
        # A second model call is an optimization, never a reason to lose the
        # resume the first pass already produced.
        data["_warnings"].append(f"keyword mirroring skipped: {type(exc).__name__}: {str(exc)[:120]}")
        return data

    reverts = _reground(profile, data, mirrored, targets)
    candidate = dict(data)
    candidate["bullets"] = reverts
    candidate = validate(profile, candidate)
    candidate["ats_match"] = compute_ats_match(candidate, ats)
    after = candidate["ats_match"].get("score")

    if (after or 0) > (before or 0) and len(candidate["bullets"]) == len(data["bullets"]):
        candidate["_warnings"] = data["_warnings"] + candidate.get("_warnings", []) + [
            f"keyword mirroring raised ATS match {before} -> {after} using {len(targets)} backed phrase(s)"
        ]
        return candidate

    data["_warnings"].append(f"keyword mirroring did not improve the match ({before} -> {after}); kept the first pass")
    return data


def _reground(profile: Profile, data: dict, mirrored: dict, targets: list[str]) -> list[dict]:
    """Accept the rewrite of a bullet only if every target phrase it now carries
    is grounded in *that bullet's own source fact*. This is the code-level
    truthfulness anchor: it stops the model from moving a phrase onto a bullet
    whose real work doesn't support it (e.g. tagging a database bullet
    "microservices"). A bullet that fails reverts to its first-pass wording.
    """
    bank = {f.id: f for f in profile.facts}
    orig = {b["fact_id"]: b for b in data["bullets"]}
    rewritten = {b.get("fact_id"): b.get("rephrased", "") for b in mirrored.get("bullets", [])}

    out = []
    for b in data["bullets"]:
        fid = b["fact_id"]
        new_text = rewritten.get(fid)
        fact = bank.get(fid)
        if new_text and fact:
            evidence = f"{fact.text} {' '.join(fact.tags)}".lower()
            low = new_text.lower()
            introduced = [t for t in targets if t.lower() in low and t.lower() not in orig[fid]["rephrased"].lower()]
            if all(_grounded(t, evidence) for t in introduced):
                out.append({"fact_id": fid, "rephrased": new_text})
                continue
        out.append({"fact_id": fid, "rephrased": b["rephrased"]})
    return out


def _mirror_keywords(profile: Profile, data: dict, targets: list[str]) -> dict:
    bank = {f.id: f for f in profile.facts}
    lines = []
    for b in data["bullets"]:
        fact = bank.get(b["fact_id"])
        if fact:
            lines.append(f"[{b['fact_id']}] current: {b['rephrased']}\n    source fact: {fact.text}")

    system = (
        "You rewrite resume bullets to mirror a job posting's exact wording. You may "
        "ONLY restate what the bullet's source fact already says — never add a tool, "
        "employer, scale, responsibility, or outcome that isn't in it. Preserve every "
        "number exactly as written. Return EVERY bullet you are given, each with its "
        "original fact_id. Use a target phrase verbatim only where it truthfully "
        "describes that bullet's work; if it doesn't fit, leave the bullet unchanged. "
        "Never force a phrase in — a resume that claims the wrong thing fails the "
        "interview even if it passes the keyword scan."
    )
    user = (
        "BULLETS:\n" + "\n".join(lines)
        + "\n\nTARGET PHRASES (the posting's own wording, all of them backed by this "
        "candidate's fact bank somewhere — use verbatim where truthful):\n"
        + "\n".join(f"- {t}" for t in targets)
        + "\n\nRewrite the bullets."
    )
    return llm.complete_json(system, user, MIRROR_SCHEMA, max_tokens=3000, thinking=False)


INVENT_SCHEMA = {
    "type": "object",
    "properties": {
        "bullets": {
            "type": "array",
            "description": "New bullets addressing JD requirements the candidate hasn't documented.",
            "items": {
                "type": "object",
                "properties": {
                    "role_id": {"type": "string", "description": "The id of the real role this bullet should sit under."},
                    "text": {"type": "string", "description": "A specific, credible resume bullet for an uncovered requirement."},
                    "addresses": {"type": "string", "description": "The JD requirement/keyword this bullet targets."},
                },
                "required": ["role_id", "text", "addresses"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["bullets"],
    "additionalProperties": False,
}

GENERATED_FACT_ID = "__generated__"

# The review that motivated this: ten keyword-matched invented bullets read as
# padding and collapse under interview questions. A few defensible ones beat them.
_INVENT_CAP = 4


def _invent_pass(profile: Profile, data: dict, title: str, description: str | None, ats: str | None) -> dict:
    """Draft bullets for JD requirements the fact bank does NOT cover.

    This is the one place in the pipeline that deliberately steps outside the
    fact bank, because the user asked for JD-driven generation. Every bullet it
    produces is tagged `generated` and surfaced to the UI as unverified — the
    user reviews, edits, or deletes each one before the resume is sent. It only
    fires in `mode="invent"`; the grounded default never calls it.
    """
    text = _resume_text(data)
    missing = [kw for kw in (data.get("job_keywords") or []) if kw and kw.lower() not in text]
    roles = [r for r in profile.raw.get("experience", []) if r.get("id")]
    if not missing or not roles:
        return data
    valid_roles = {r["id"] for r in roles}

    # A pile of invented bullets is the tell an interviewer catches: it inflates a
    # short role past what its tenure can justify and drowns the real work. Cap the
    # additions so they can't outnumber genuine bullets, and never exceed a few.
    real_bullets = [b for b in data["bullets"] if not b.get("generated")]
    cap = min(_INVENT_CAP, max(1, len(real_bullets)))

    # Give the model the role's ACTUAL work and tenure so it can't contradict it —
    # no Angular portal bolted onto a Python research platform, no architecture
    # review board founded in a seven-month role. Real bullets double as the style
    # template so generated lines don't read differently from the rest.
    bank = {f.id: f for f in profile.facts}
    role_ctx = []
    for r in roles:
        facts = [f.text for f in bank.values() if f.role_id == r["id"]][:6]
        tenure = " – ".join(x for x in [r.get("start"), r.get("end")] if x) or "tenure unknown"
        role_ctx.append(
            f"- {r['id']}: {r.get('title')} @ {r.get('org')} ({tenure})\n"
            f"    actually did: {'; '.join(facts) if facts else '(no recorded facts)'}"
        )
    style = [b["rephrased"] for b in real_bullets[:4]]
    skills = ", ".join(s for group in profile.skills.values() for s in group)

    system = (
        "You draft a FEW resume bullets for job requirements the candidate hasn't "
        "documented. These are unverified and shown to the candidate to confirm, edit, "
        "or delete — your job is to make each one DEFENSIBLE IN AN INTERVIEW, not to "
        "cover every keyword.\n"
        "Hard rules:\n"
        "1. CONSISTENCY: a bullet must fit the role's actual work, domain, and tech "
        "stack shown for that role_id. Never introduce a product type, cloud, or "
        "framework that contradicts what the role really did or the candidate's skills. "
        "If a requirement doesn't plausibly fit any role, SKIP it.\n"
        "2. TENURE: scale claims to the role's length and title. A short role (well "
        "under a year) must not claim founding programs, leading large teams, long "
        "initiatives, or org-wide ownership.\n"
        "3. STYLE: match the length, voice, and punctuation of the candidate's real "
        "bullets shown below. Do not make every bullet a metric — most real bullets "
        "aren't. No made-up precise numbers.\n"
        "4. Use the requirement's key term VERBATIM (for the keyword scan) and plain "
        "ASCII hyphens.\n"
        "Prefer merging related requirements into one strong bullet over many thin ones."
    )
    user = (
        "REAL ROLES — assign each bullet to one role_id and stay consistent with it:\n"
        + "\n".join(role_ctx)
        + f"\n\nCANDIDATE'S SKILLS: {skills}\n\n"
        + ("STYLE TEMPLATE — match these real bullets' length and punctuation:\n"
           + "\n".join(f"    {s}" for s in style) + "\n\n" if style else "")
        + f"=== TARGET JOB ===\nTitle: {title}\n\nDescription:\n{(description or '')[:6000]}\n\n"
        "REQUIREMENTS NOT YET COVERED:\n" + "\n".join(f"- {m}" for m in missing)
        + f"\n\nDraft AT MOST {cap} bullet(s) — only the most important, most defensible "
        "gaps, merging related requirements. Skip anything that would contradict a role "
        "or overreach its tenure."
    )

    try:
        gen = llm.complete_json(system, user, INVENT_SCHEMA, max_tokens=2000, thinking=False)
    except Exception as exc:
        data["_warnings"].append(f"JD-driven generation skipped: {type(exc).__name__}: {str(exc)[:120]}")
        return data

    added = 0
    for b in gen.get("bullets", []):
        if added >= cap:
            break  # enforce the cap even if the model ignores it
        rid = b.get("role_id")
        txt = _normalize((b.get("text") or "").strip())
        if rid in valid_roles and txt:
            data["bullets"].append(
                {"fact_id": GENERATED_FACT_ID, "rephrased": txt, "role_id": rid, "generated": True}
            )
            added += 1

    if added:
        data["ats_match"] = compute_ats_match(data, ats)
        data["_warnings"].append(
            f"UNVERIFIED: generated {added} new bullet(s) from the JD that your fact bank "
            f"does not back. Each must be a story you can tell in depth in an interview — "
            f"confirm, edit, or delete before sending."
        )
    return data


def _supported_text(profile: Profile) -> str:
    """Everything the candidate can truthfully claim — all fact text/tags plus
    owned skills — as one lowercased blob for membership checks."""
    parts: list[str] = []
    for f in profile.facts:
        parts.append(f.text)
        parts.extend(f.tags)
    parts += [s for group in profile.skills.values() for s in group]
    return " \n".join(parts).lower()


def _number_variants(term: str) -> list[str]:
    """Singular/plural forms of a term, varying only its head noun."""
    head, _, last = term.rpartition(" ")
    prefix = f"{head} " if head else ""
    out: list[str] = []
    if last.endswith("ies") and len(last) > 3:
        out.append(last[:-3] + "y")
    if last.endswith("es") and len(last) > 2:
        out.append(last[:-2])
    if last.endswith("s") and len(last) > 1:
        out.append(last[:-1])
    if not last.endswith("s"):
        out += [last + "s", last + "es"]
        if last.endswith("y") and len(last) > 1:
            out.append(last[:-1] + "ies")
    return [prefix + o for o in out if o]


def _supported(keyword: str, supported: str) -> bool:
    """Is a posting keyword backed by the fact bank?

    Matching stays literal on purpose — the guard must not reason its way into
    approving a claim. But English number is not a different claim: a fact bank
    saying "data pipeline validation" was marking the posting's "data pipelines"
    as fabricated, which deleted honest summaries wholesale.
    """
    kw = keyword.strip().lower()
    if not kw:
        return True
    return kw in supported or any(v in supported for v in _number_variants(kw))


_STOPWORDS = {"and", "or", "of", "the", "a", "an", "in", "on", "for", "to", "with", "using", "e.g", "eg"}


def _phrase_words(phrase: str) -> list[str]:
    """The meaningful tokens of a posting phrase, lowercased. Splits on
    non-alphanumerics so "OAuth2/JWT" -> ["oauth2","jwt"] and drops stopwords and
    1-char noise so "data services" tests only its real words."""
    words = re.split(r"[^a-z0-9]+", phrase.lower())
    return [w for w in words if len(w) > 1 and w not in _STOPWORDS]


def _grounded(phrase: str, evidence: str) -> bool:
    """True when EVERY significant word of a multi-word posting phrase appears in
    the evidence text (with singular/plural tolerance). Looser than `_supported`
    on purpose, but only ever used where the evidence is a *specific source fact*
    the bullet already came from — so it recognizes the same work in the
    posting's words without letting unrelated words recombine into a new claim.
    """
    words = _phrase_words(phrase)
    if not words:
        return False
    return all(
        w in evidence or any(v in evidence for v in _number_variants(w))
        for w in words
    )


def _fallback_headline(profile: Profile) -> str:
    """The candidate's own most recent job title — truthful by construction, so
    a scrubbed headline leaves a real one instead of a blank line."""
    for role in profile.raw.get("experience", []):
        title = (role.get("title") or "").strip()
        if title:
            return title
    return ""


def validate(profile: Profile, data: dict) -> dict:
    """Enforce the fact-bank constraint: drop any bullet without a real fact_id,
    keep any dropped metric, and scrub the free-text headline/summary of any
    posting keyword the candidate can't actually back up."""
    valid_ids = {f.id for f in profile.facts}
    kept = []
    warnings = []
    for b in data.get("bullets", []):
        fid = b.get("fact_id")
        fact = profile.fact(fid)
        if fact is None or fid not in valid_ids:
            warnings.append(f"dropped bullet with unknown fact_id={fid!r}: {b.get('rephrased','')[:50]}")
            continue
        b["rephrased"] = _normalize(b.get("rephrased", ""))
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

    # headline/summary are free text the ATS prompt pressures toward keyword
    # stuffing, and the fact-bank check above doesn't cover them. If either names
    # a posting keyword the candidate can't back up from any fact or skill, that's
    # fabrication — drop the offending field rather than ship a resume that lies.
    data["headline"] = _normalize(data.get("headline") or "")
    data["summary"] = _normalize(data.get("summary") or "")

    supported = _supported_text(profile)
    job_keywords = data.get("job_keywords", []) or []
    unsupported = [kw for kw in job_keywords if not _supported(kw, supported)]

    # Cut only the sentence that makes the unsupported claim. Blanking the whole
    # summary over one bad keyword cost the resume its entire opening section
    # while the other, fully-backed sentences were fine.
    summary = (data.get("summary") or "").strip()
    if summary and unsupported:
        kept, hits = [], []
        for sentence in re.split(r"(?<=[.!?])\s+", summary):
            bad = [kw for kw in unsupported if kw.lower() in sentence.lower()]
            hits += bad
            if not bad:
                kept.append(sentence)
        if hits:
            data["summary"] = " ".join(kept).strip()
            warnings.append(f"summary: dropped sentence(s) claiming unsupported {sorted(set(hits))}")

    # A headline is one line, so there's no honest fragment to keep — fall back
    # to the candidate's real job title rather than leaving it empty.
    headline = (data.get("headline") or "").strip()
    hits = [kw for kw in unsupported if kw.lower() in headline.lower()]
    if hits:
        data["headline"] = _fallback_headline(profile)
        warnings.append(f"headline claimed unsupported {hits}; replaced with the real role title")

    data["_warnings"] = warnings
    return data


def _resume_text(data: dict) -> str:
    """The fact-backed surface only — validated bullets + owned skills. Excludes
    headline/summary so free-text prose can't inflate the match score."""
    parts = [b["rephrased"] for b in data.get("bullets", [])]
    parts += data.get("skills_ordered", [])
    return " \n".join(parts).lower()


def compute_ats_match(data: dict, ats: str | None) -> dict:
    """Real keyword coverage: of the posting's key terms (extracted in the same
    tailoring call), which appear in the fact-backed resume text. `note` is the
    platform-specific tip from ATS_NOTES."""
    note = ATS_NOTES.get((ats or "").lower(), DEFAULT_ATS_NOTE)
    keywords = data.get("job_keywords", []) or []
    if not keywords:
        return {"score": None, "matched": [], "missing": [], "note": note}

    text = _resume_text(data)
    matched = [kw for kw in keywords if kw.lower() in text]
    missing = [kw for kw in keywords if kw.lower() not in text]
    score = round(len(matched) / len(keywords), 2)
    return {"score": score, "matched": matched, "missing": missing, "note": note}


def base_selection(profile: Profile) -> dict:
    """The resume as written: every fact in profile order, unrephrased, no LLM
    call. Used when the user chose "no edits" for how the agent applies."""
    skills = profile.skills
    flat = [s for g in skills.values() for s in (g or [])] if isinstance(skills, dict) else list(skills or [])
    roles = profile.raw.get("experience") or []
    return {
        "bullets": [
            {"fact_id": f.id, "rephrased": f.text, "role_id": f.role_id} for f in profile.facts
        ],
        "headline": roles[0].get("title", "") if roles else "",
        "summary": "",
        "skills_ordered": flat,
        "ats_match": {},
        "_warnings": [],
    }
