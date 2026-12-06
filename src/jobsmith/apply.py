"""One-click apply orchestration: tailor the resume, render the PDF, record it.

This is the seam the user's "one click" hits. It does the deterministic,
safe-to-automate part end to end — tailor, render, log — and stops at the point
where a human should look before anything is submitted. The browser autofill
layer plugs in after `resume_path` is set.
"""

from __future__ import annotations

import secrets
from pathlib import Path

from . import coverletter
from . import profile as profile_mod
from . import resume, tailor
from . import settings as settings_mod
from .db import Application, Job, session, utcnow

ADHOC_PREFIX = "adhoc-"


def apply_to_job(job_id: int, profile_id: str | None = None) -> dict:
    """Tailor + render a resume for one job. Returns a result summary.
    `profile_id` picks the resume profile; otherwise the one already chosen
    for this application, else the default."""
    with session() as s:
        existing = s.query(Application).filter_by(job_id=job_id).one_or_none()
        profile_id = profile_id or (existing.profile_id if existing else None)
    prof = profile_mod.load(profile_id)

    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise ValueError(f"no job {job_id}")
        title, description, url = job.title, job.description, job.url
        company = job.employer.name
        ats = job.employer.ats
        slug = f"{job.employer.slug}-{job.id}"

        app = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if app is None:
            app = Application(job_id=job_id)
            s.add(app)
        app.status = "tailoring"
        app.profile_id = prof.id
        app.log = (app.log or []) + [f"one-click apply started (profile: {prof.name})"]
        s.commit()

    style = prof.apply_style
    edits = style.get("resume_edits", "honest")
    if edits == "none":
        selection = tailor.base_selection(prof)
    else:
        selection = tailor.select_facts(
            prof, title, description, ats=ats, mode="invent" if edits == "aggressive" else "grounded"
        )
    pdf_path = resume.render_pdf(prof, selection, slug)
    ats_match = selection.get("ats_match") or {}

    letter, letter_path, letter_note = None, None, None
    if style.get("cover_letter"):
        try:
            body = coverletter.generate(prof, title, company, description)
            letter = coverletter.compose(prof, body, company)
            letter_path = str(coverletter.render_pdf(prof, letter, slug, settings_mod.application_email()))
        except Exception as exc:
            # A cover letter is optional on nearly every form; failing one must
            # not block the application.
            letter_note = f"cover letter skipped: {str(exc)[:120]}"

    with session() as s:
        app = s.query(Application).filter_by(job_id=job_id).one()
        app.status = "tailored"
        app.resume_path = str(pdf_path)
        app.ats_score = ats_match.get("score")
        app.ats_missing = ats_match.get("missing", [])
        app.tailoring = tailoring_record(prof, selection, edits)
        # No-edit resumes need no approval; otherwise the user's setting decides.
        app.resume_approved = edits == "none" or bool(style.get("auto_approve_edits", True))
        app.cover_letter, app.cover_letter_path = letter, letter_path
        app.log = (app.log or []) + [
            f"selected {len(selection['bullets'])} bullets ({edits} edits)",
            *(f"warning: {w}" for w in selection.get("_warnings", [])),
            f"rendered {pdf_path.name}",
            *([f"wrote cover letter"] if letter else []),
            *([letter_note] if letter_note else []),
        ]
        s.commit()

    return {
        "job_id": job_id,
        "apply_url": url,
        "resume_path": str(pdf_path),
        "resume_url": f"/resume/{job_id}",
        "bullets": len(selection["bullets"]),  # count, kept for `jobsmith tailor`'s console output
        "bullet_list": [
            {"fact_id": b["fact_id"], "rephrased": b["rephrased"], "role_id": b["role_id"]}
            for b in selection["bullets"]
        ],
        "headline": selection.get("headline", ""),
        "summary": selection.get("summary", ""),
        "skills_ordered": selection.get("skills_ordered", []),
        "ats": ats,
        "ats_match": ats_match,
        "warnings": selection.get("_warnings", []),
        "using_example_profile": profile_mod.using_example(),
    }


def tailoring_record(prof, selection: dict, edits: str) -> dict:
    """What review shows: each bullet beside the fact it came from."""
    bank = {f.id: f for f in prof.facts}
    return {
        "edits": edits,
        "headline": selection.get("headline", ""),
        "summary": selection.get("summary", ""),
        "skills_ordered": selection.get("skills_ordered", []),
        "bullets": [
            {
                "fact_id": b["fact_id"], "role_id": b.get("role_id"),
                "original": bank[b["fact_id"]].text if b["fact_id"] in bank else "",
                "rephrased": b["rephrased"], "generated": bool(b.get("generated")),
            }
            for b in selection["bullets"]
        ],
        "warnings": selection.get("_warnings", []),
        "ats_match": selection.get("ats_match") or {},
    }


def rerender(job_id: int, edits: dict) -> str:
    """Re-render an application's resume after the user edited the tailored
    bullets, headline or summary in review. Edited text is the user's own, so
    it isn't re-validated against the fact bank."""
    with session() as s:
        app = s.query(Application).filter_by(job_id=job_id).one()
        rec = dict(app.tailoring or {})
        slug = f"{app.job.employer.slug}-{job_id}"
        profile_id = app.profile_id
    if not rec.get("bullets"):
        raise ValueError("nothing tailored yet")
    by_id = {b["fact_id"]: b for b in edits.get("bullets") or [] if b.get("fact_id")}
    bullets = []
    for b in rec["bullets"]:
        e = by_id.get(b["fact_id"])
        if e is not None and e.get("remove"):
            continue
        if e is not None and isinstance(e.get("rephrased"), str) and e["rephrased"].strip():
            b = {**b, "rephrased": e["rephrased"].strip(), "edited": True}
        bullets.append(b)
    rec["bullets"] = bullets
    for k in ("headline", "summary"):
        if isinstance(edits.get(k), str):
            rec[k] = edits[k].strip()
    prof = profile_mod.load(profile_id)
    selection = {**rec, "bullets": [{"fact_id": b["fact_id"], "rephrased": b["rephrased"], "role_id": b.get("role_id")} for b in bullets]}
    path = resume.render_pdf(prof, selection, slug)
    with session() as s:
        app = s.query(Application).filter_by(job_id=job_id).one()
        app.tailoring, app.resume_path = rec, str(path)
        app.log = (app.log or []) + ["resume edited in review and re-rendered"]
        s.commit()
    return str(path)


def tailor_for_description(
    title: str,
    description: str,
    ats: str | None = None,
    company: str | None = None,
    mode: str = "grounded",
) -> dict:
    """Tailor against a pasted job description that has no Job row behind it.

    Same fact-bank selection and render path as `apply_to_job` — the difference
    is that nothing is written to the Application queue, because the posting
    lives wherever the user copied it from and there's no employer/ATS record to
    hang a status on. The rendered PDF is keyed by an unguessable token instead
    of a job id so `/resume/adhoc/{token}` can serve it back.
    """
    prof = profile_mod.load()
    token = secrets.token_hex(8)

    selection = tailor.select_facts(prof, title, description, ats=ats, mode=mode)
    pdf_path = resume.render_pdf(prof, selection, f"{ADHOC_PREFIX}{token}")

    return {
        "token": token,
        "title": title,
        "company": company or "",
        "mode": mode,
        "resume_path": str(pdf_path),
        "resume_url": f"/resume/adhoc/{token}",
        "bullets": len(selection["bullets"]),
        "generated_count": sum(1 for b in selection["bullets"] if b.get("generated")),
        "bullet_list": [
            {
                "fact_id": b["fact_id"],
                "rephrased": b["rephrased"],
                "role_id": b["role_id"],
                "generated": bool(b.get("generated")),
            }
            for b in selection["bullets"]
        ],
        "headline": selection.get("headline", ""),
        "summary": selection.get("summary", ""),
        "skills_ordered": selection.get("skills_ordered", []),
        "ats": ats,
        "ats_match": selection.get("ats_match") or {},
        "warnings": selection.get("_warnings", []),
        "using_example_profile": profile_mod.using_example(),
    }
