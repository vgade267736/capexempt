"""One-click apply orchestration: tailor the resume, render the PDF, record it.

This is the seam the user's "one click" hits. It does the deterministic,
safe-to-automate part end to end — tailor, render, log — and stops at the point
where a human should look before anything is submitted. The browser autofill
layer plugs in after `resume_path` is set.
"""

from __future__ import annotations

from pathlib import Path

from . import profile as profile_mod
from . import resume, tailor
from .db import Application, Job, session, utcnow


def apply_to_job(job_id: int) -> dict:
    """Tailor + render a resume for one job. Returns a result summary."""
    prof = profile_mod.load()

    with session() as s:
        job = s.get(Job, job_id)
        if job is None:
            raise ValueError(f"no job {job_id}")
        title, description, url = job.title, job.description, job.url
        slug = f"{job.employer.slug}-{job.id}"

        app = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if app is None:
            app = Application(job_id=job_id)
            s.add(app)
        app.status = "tailoring"
        app.log = (app.log or []) + ["one-click apply started"]
        s.commit()

    selection = tailor.select_facts(prof, title, description)
    pdf_path = resume.render_pdf(prof, selection, slug)

    with session() as s:
        app = s.query(Application).filter_by(job_id=job_id).one()
        app.status = "tailored"
        app.resume_path = str(pdf_path)
        app.log = (app.log or []) + [
            f"selected {len(selection['bullets'])} bullets",
            *(f"warning: {w}" for w in selection.get("_warnings", [])),
            f"rendered {pdf_path.name}",
        ]
        s.commit()

    return {
        "job_id": job_id,
        "apply_url": url,
        "resume_path": str(pdf_path),
        "bullets": len(selection["bullets"]),
        "headline": selection.get("headline", ""),
        "warnings": selection.get("_warnings", []),
        "using_example_profile": profile_mod.using_example(),
    }
