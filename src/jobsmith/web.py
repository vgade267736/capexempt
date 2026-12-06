"""Web UI: the job feed, an employer's cap-exempt evidence, and the apply queue.

FastAPI + HTMX, server-rendered. No build step, no node_modules — the whole
point is that this runs locally with `docker compose up`.
"""

from __future__ import annotations

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pathlib import Path
from sqlalchemy import func

from . import eligibility
from .db import Application, Employer, Job, init_db, session

app = FastAPI(title="jobsmith")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))

from .api import router as api_router  # noqa: E402

app.include_router(api_router)


@app.on_event("startup")
def _startup():
    init_db()
    # Autopilot runs inside this process; it does nothing until enabled.
    from . import autopilot, inbox

    autopilot.start()
    # The inbox watcher checks the application inbox every few minutes,
    # whether or not autopilot is on.
    inbox.start()


@app.get("/", response_class=HTMLResponse)
def feed(
    request: Request,
    q: str = "",
    min_score: float = 0.35,
    category: str = "",
    remote: bool = False,
    include_risky: bool = False,
    limit: int = 100,
):
    with session() as s:
        query = (
            s.query(Job)
            .join(Employer)
            .filter(eligibility.eligible(), Job.relevance >= min_score)
        )
        if q:
            query = query.filter(Job.title.ilike(f"%{q}%"))
        if category:
            query = query.filter(Employer.exempt_category == category)
        if remote:
            query = query.filter(Job.remote.is_(True))
        if not include_risky:
            query = query.filter(Employer.citizenship_risk.is_(False))

        jobs = query.order_by(Job.relevance.desc(), Job.first_seen.desc()).limit(limit).all()

        applied = {a.job_id for a in s.query(Application).all()}
        stats = {
            "employers": s.query(Employer).count(),
            "verified": s.query(Employer).filter(Employer.ats_verified_at.isnot(None)).count(),
            "jobs": s.query(Job).count(),
            "disqualified": s.query(Job).filter(~eligibility.eligible()).count(),
        }
        cats = [c for (c,) in s.query(Employer.exempt_category).distinct()]

        return templates.TemplateResponse(
            request,
            "feed.html",
            {
                "jobs": jobs,
                "applied": applied,
                "stats": stats,
                "cats": sorted(cats),
                "f": {
                    "q": q,
                    "min_score": min_score,
                    "category": category,
                    "remote": remote,
                    "include_risky": include_risky,
                },
            },
        )


@app.get("/job/{job_id}", response_class=HTMLResponse)
def job_detail(request: Request, job_id: int):
    with session() as s:
        job = s.get(Job, job_id)
        return templates.TemplateResponse(
            request, "job.html",
            {"job": job, "emp": job.employer, "app": job.application},
        )


@app.post("/queue/{job_id}")
def queue(job_id: int):
    """Add a job to the apply queue. This is the button that will eventually
    trigger tailoring + autofill; for now it records intent."""
    with session() as s:
        if not s.query(Application).filter_by(job_id=job_id).one_or_none():
            s.add(Application(job_id=job_id, status="queued", log=["queued from feed"]))
            s.commit()
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.post("/apply/{job_id}")
def one_click_apply(job_id: int):
    """One-click: tailor the resume, render the PDF, record the application.
    Stops before submission — the tailored PDF and the real apply URL are shown
    for a human to finish."""
    from . import apply as apply_mod

    try:
        apply_mod.apply_to_job(job_id)
    except Exception as exc:
        with session() as s:
            a = s.query(Application).filter_by(job_id=job_id).one_or_none()
            if a:
                a.status = "error"
                a.log = (a.log or []) + [f"apply failed: {str(exc)[:200]}"]
                s.commit()
    return RedirectResponse(f"/job/{job_id}", status_code=303)


@app.get("/resume/adhoc/{token}")
def resume_pdf_adhoc(token: str):
    """Serve a resume tailored from a pasted JD (no Application row to look up)."""
    import re

    from fastapi.responses import FileResponse

    from . import apply as apply_mod
    from . import resume as resume_mod

    # The token becomes a filesystem path, so accept only the shape we mint.
    if not re.fullmatch(r"[0-9a-f]{16}", token):
        return HTMLResponse("No resume yet.", status_code=404)

    path = resume_mod.OUT / f"{apply_mod.ADHOC_PREFIX}{token}" / "resume.pdf"
    if path.exists():
        return FileResponse(str(path), media_type="application/pdf", filename="resume.pdf")
    return HTMLResponse("No resume yet.", status_code=404)


def _resume_name(a: Application) -> str:
    """"Jane Doe resume - Acme.pdf": what a recruiter's download folder shows."""
    import re

    from . import profile as profile_mod
    from .networking import company_name

    who = profile_mod.full_name(profile_mod.load(a.profile_id).contact) or "Resume"
    co = re.sub(r"[^\w .&-]+", "", company_name(a.job.employer.name)).strip(" .")
    return f"{who} resume - {co}.pdf"


@app.get("/resume/{job_id}")
def resume_pdf(job_id: int, download: bool = False):
    """The tailored resume. Shown inline (so it can be previewed in the app)
    unless `download=1`."""
    from fastapi.responses import FileResponse

    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a and a.resume_path and Path(a.resume_path).exists():
            return FileResponse(a.resume_path, media_type="application/pdf", filename=_resume_name(a),
                                content_disposition_type="attachment" if download else "inline")
    return HTMLResponse("No resume yet.", status_code=404)


@app.get("/resume/{job_id}/page/{n}.png")
def resume_page(job_id: int, n: int):
    """One page of the tailored resume as an image, for the preview."""
    from fastapi.responses import FileResponse

    from . import resume as resume_mod

    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        path = a.resume_path if a else None
    if not path or not Path(path).exists():
        return HTMLResponse("No resume yet.", status_code=404)
    try:
        pages = resume_mod.preview_pages(path)
    except Exception:
        pages = []
    if not 1 <= n <= len(pages):
        return HTMLResponse("No such page.", status_code=404)
    return FileResponse(pages[n - 1], media_type="image/png", headers={"Cache-Control": "no-cache"})


@app.get("/queue", response_class=HTMLResponse)
def queue_list(request: Request):
    with session() as s:
        apps = s.query(Application).order_by(Application.created_at.desc()).all()
        return templates.TemplateResponse(request, "queue.html", {"apps": apps})


@app.post("/queue/{job_id}/status")
def set_status(job_id: int, status: str = Form(...)):
    with session() as s:
        a = s.query(Application).filter_by(job_id=job_id).one_or_none()
        if a:
            a.status = status
            a.log = (a.log or []) + [f"status -> {status}"]
            s.commit()
    return RedirectResponse("/queue", status_code=303)


@app.get("/employers", response_class=HTMLResponse)
def employers(request: Request, only_verified: bool = False):
    with session() as s:
        q = s.query(
            Employer, func.count(Job.id).label("njobs")
        ).outerjoin(Job).group_by(Employer.id)
        if only_verified:
            q = q.filter(Employer.ats_verified_at.isnot(None))
        rows = q.order_by(Employer.lca_count.desc().nullslast()).limit(300).all()
        return templates.TemplateResponse(
            request, "employers.html",
            {"rows": rows, "only_verified": only_verified},
        )
