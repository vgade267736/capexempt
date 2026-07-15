from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table

from . import atsdetect, ellis, ipeds
from . import ingest as ingest_mod
from . import registry
from .db import Employer, Job, init_db, session

app = typer.Typer(help="Find and apply to jobs at cap-exempt H-1B employers.", no_args_is_help=True)
console = Console()


@app.command("import-ellis")
def import_ellis(
    max_pages: int = typer.Option(None, help="Stop after N pages (for testing)"),
):
    """Import the Ellis cap-exempt directory (~2,350 employers with LCA data)."""
    init_db()
    console.print("Importing ellis.com cap-exempt directory...")
    added, updated = ellis.import_all(max_pages=max_pages)
    with session() as s:
        total = s.query(Employer).count()
    console.print(f"[green]Imported.[/] {added} new, {updated} updated, {total} employers total.")


@app.command("import-ipeds")
def import_ipeds():
    """Add all US public/nonprofit degree-granting institutions from IPEDS."""
    init_db()
    console.print("Importing IPEDS higher-ed directory (all 50 states + DC + PR)...")
    added, matched, skipped = ipeds.import_all()
    with session() as s:
        total = s.query(Employer).count()
    console.print(
        f"[green]Imported.[/] {added} new institutions added, {matched} already in registry, "
        f"{skipped} skipped (for-profit or non-degree). {total} employers total."
    )


@app.command()
def seed():
    """Apply the curated overlay in data/employers.yaml (ATS hints, clearance flags)."""
    init_db()
    attached, created = registry.load_seed()
    with session() as s:
        total = s.query(Employer).count()
    console.print(
        f"[green]Overlay applied.[/] {attached} attached to existing employers, "
        f"{created} new. {total} total."
    )


@app.command()
def discover(
    only: str = typer.Option(None, help="Limit to one employer slug"),
    top: int = typer.Option(100, help="Probe the N employers with the most LCA filings"),
):
    """Resolve live Workday endpoints, prioritizing the heaviest sponsors."""
    init_db()
    console.print(f"Probing Workday endpoints for top {top} sponsors (takes a few minutes)...")
    verified = registry.discover(only=only, top=None if only else top)

    table = Table("employer", "verified endpoint", "open jobs")
    for slug, endpoint, total in sorted(verified, key=lambda v: -v[2])[:40]:
        table.add_row(slug, endpoint, str(total))
    console.print(table)
    console.print(f"[green]{len(verified)}[/] employers with a live Workday endpoint.")


@app.command()
def detect(
    top: int = typer.Option(100, help="Fingerprint the N biggest sponsors we can't crawl yet"),
    only: str = typer.Option(None, help="Limit to one employer slug"),
    workers: int = typer.Option(4),
):
    """Detect each employer's real ATS by watching a browser load its careers page."""
    init_db()
    console.print(f"Fingerprinting ATS platforms (Chromium, {workers} workers)...")
    results = atsdetect.detect_all(top=top, workers=workers, only=only)

    found = [r for r in results if r["ats"]]
    table = Table("employer", "ats", "config")
    for r in sorted(found, key=lambda r: r["ats"]):
        table.add_row(r["slug"][:34], r["ats"], str(r["config"])[:52])
    console.print(table)

    by_ats: dict[str, int] = {}
    for r in found:
        by_ats[r["ats"]] = by_ats.get(r["ats"], 0) + 1
    console.print(f"[green]{len(found)}/{len(results)}[/] detected: " +
                  ", ".join(f"{k}={v}" for k, v in sorted(by_ats.items(), key=lambda x: -x[1])))


@app.command()
def verify(only: str = typer.Option(None, help="Limit to one employer slug")):
    """Verify non-Workday employers by calling their connector for real."""
    init_db()
    rows = registry.verify_connectors(only=only)
    table = Table("employer", "ats", "result")
    for slug, ats, res in rows:
        table.add_row(slug[:36], ats, str(res))
    console.print(table)
    live = sum(1 for _, _, r in rows if isinstance(r, int))
    console.print(f"[green]{live}/{len(rows)}[/] non-Workday employers now crawlable.")


@app.command()
def crawl(
    only: str = typer.Option(None, help="Limit to one employer slug"),
    limit: int = typer.Option(None, help="Max postings per employer (for testing)"),
):
    """Fetch postings from every verified employer and score them."""
    init_db()
    for slug, new, upd, err in ingest_mod.ingest_all(only=only, limit=limit):
        if err:
            console.print(f"  [red]{slug}[/]: {err}")
        else:
            console.print(f"  [green]{slug}[/]: {new} new, {upd} updated")


@app.command()
def jobs(
    min_score: float = typer.Option(0.35, help="Minimum relevance"),
    limit: int = typer.Option(30),
    include_risky: bool = typer.Option(False, help="Include clearance-heavy employers"),
):
    """Show the ranked job feed."""
    init_db()
    with session() as s:
        q = (
            s.query(Job)
            .join(Employer)
            .filter(Job.disqualified.is_(None), Job.relevance >= min_score)
        )
        if not include_risky:
            q = q.filter(Employer.citizenship_risk.is_(False))
        rows = q.order_by(Job.relevance.desc()).limit(limit).all()

        table = Table("score", "title", "employer", "location", "posted")
        for j in rows:
            table.add_row(
                f"{j.relevance:.2f}",
                j.title[:58],
                j.employer.slug,
                (j.location or "")[:26],
                (j.posted_on or "")[:18],
            )
        console.print(table)

        total = s.query(Job).count()
        dq = s.query(Job).filter(Job.disqualified.isnot(None)).count()
        console.print(f"\n{len(rows)} shown · {total} crawled · {dq} disqualified (no sponsorship)")


@app.command()
def tailor(job_id: int = typer.Argument(..., help="Job id from `capex jobs`")):
    """Tailor and render an ATS-ready resume PDF for one job (one-click apply)."""
    from . import apply as apply_mod

    init_db()
    res = apply_mod.apply_to_job(job_id)
    if res["using_example_profile"]:
        console.print("[yellow]Using data/profile.example.yaml — copy it to data/profile.yaml and fill it in.[/]")
    console.print(f"[green]Resume ready:[/] {res['resume_path']}")
    console.print(f"Headline: {res['headline']}")
    console.print(f"{res['bullets']} bullets selected. Apply at: {res['apply_url']}")
    for w in res["warnings"]:
        console.print(f"  [yellow]![/] {w}")


@app.command()
def stats():
    """Registry and crawl coverage, by exemption category."""
    init_db()
    with session() as s:
        cats = [c for (c,) in s.query(Employer.exempt_category).distinct()]
        table = Table("category", "employers", "sponsors (LCA>0)", "ats verified", "jobs")
        for cat in sorted(cats):
            emps = s.query(Employer).filter_by(exempt_category=cat)
            sponsors = emps.filter(Employer.lca_count > 0).count()
            verified = emps.filter(Employer.ats_verified_at.isnot(None)).count()
            njobs = s.query(Job).join(Employer).filter(Employer.exempt_category == cat).count()
            table.add_row(cat, str(emps.count()), str(sponsors), str(verified), str(njobs))
        console.print(table)
        console.print(f"\nTotal employers: {s.query(Employer).count()}")


if __name__ == "__main__":
    app()
