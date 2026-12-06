from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from . import atsdetect, eligibility
from . import ingest as ingest_mod
from . import registry
from .db import Employer, Job, init_db, session

app = typer.Typer(help="jobsmith: find jobs at the companies you choose and apply to them automatically.", no_args_is_help=True)
console = Console()


@app.command("add-company")
def add_company(
    name: str = typer.Argument(..., help="Company name, e.g. \"Stripe\""),
    url: str = typer.Option(None, help="Its careers page or job-board URL (helps find the board)"),
    deep: bool = typer.Option(False, help="Also try a real browser if quicker checks find nothing"),
):
    """Add any company and find its job board, then fetch its jobs."""
    from . import companies

    init_db()
    try:
        c = companies.add(name, url)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    console.print(f"{'Added' if c['created'] else 'Already have'} {c['slug']}; looking for its job board...")
    r = companies.setup(c["id"], deep=deep)
    if r["status"] == "found":
        console.print(f"[green]Found[/] its {r['ats']} board ({r['how']}): {r['new_jobs'] or 0} new jobs.")
    else:
        console.print(f"[yellow]No job board found[/] (tried {', '.join(r['tried'])}). Try again with --url and its careers page.")


@app.command("import-companies")
def import_companies(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, help=".txt (one company per line, optionally \"Name, URL\") or .csv (name[,url])"),
    workers: int = typer.Option(4, help="Companies set up at once"),
    deep: bool = typer.Option(False, help="Also try a real browser for careers pages that need one (slow)"),
    crawl: bool = typer.Option(True, help="Fetch each company's jobs once its board is found"),
):
    """Add a list of companies and find each one's job board."""
    from concurrent.futures import ThreadPoolExecutor

    from . import companies

    init_db()
    try:
        rows = companies.read_list(file)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    added = [companies.add(n, u) for n, u in rows]
    console.print(f"{sum(a['created'] for a in added)} new companies, {len(added) - sum(a['created'] for a in added)} already known. Finding job boards...")

    def one(a):
        try:
            return companies.setup(a["id"], deep=deep, crawl=crawl)
        except Exception as exc:
            return {"slug": a["slug"], "status": "error", "tried": [str(exc)[:80]]}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(one, added))
    t = Table("company", "result")
    for r in results:
        jobs = "jobs not fetched yet" if r.get("new_jobs") is None else f"{r['new_jobs']} new jobs"
        t.add_row(r["slug"], f"{r['ats']} ({r['how']}), {jobs}" if r["status"] == "found"
                  else f"not found ({', '.join(r.get('tried') or [])})")
    console.print(t)
    console.print(f"[green]{sum(r['status'] == 'found' for r in results)}[/] of {len(results)} companies have a job board.")


@app.command("import-lca")
def import_lca(
    files: list[Path] = typer.Argument(..., exists=True, dir_okay=False,
                                       help="DOL LCA disclosure files (.xlsx or .csv), e.g. LCA_Disclosure_Data_FY2026_Q1.xlsx"),
    top: int = typer.Option(3000, help="Keep the N heaviest cap-subject sponsors; cap-exempt ones are always kept"),
):
    """Build the employer registry from DOL LCA disclosure files (download them from dol.gov in a browser)."""
    from . import lca

    init_db()
    console.print(f"Reading {len(files)} LCA disclosure file(s); a full year takes a few minutes...")
    try:
        r = lca.import_files(list(files), top=top)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    console.print(f"[green]Imported.[/] {r['added']} new, {r['updated']} updated "
                  f"(from {r['employers_in_files']:,} employers in the files; {r['skipped_small_cap_subject']:,} small cap-subject ones skipped).")
    console.print("By category: " + ", ".join(f"{k} {v:,}" for k, v in sorted(r["by_category"].items(), key=lambda kv: -kv[1])))


@app.command()
def domains(
    top: int = typer.Option(500, help="Try the N heaviest sponsors that have no website domain"),
    dry_run: bool = typer.Option(False, help="Show what would be set, change nothing"),
):
    """Find employers' website domains (DOL data has none), accepting a guess only if its homepage names the employer."""
    from . import domains as domains_mod

    init_db()
    r = domains_mod.fill_missing(top=top, dry_run=dry_run)
    for name, domain in r["examples"]:
        console.print(f"  {name} -> [green]{domain}[/]")
    verb = "would set" if dry_run else "set"
    console.print(f"Checked {r['checked']}; {verb} {r['found']} domains. The rest can be added by hand in data/employers.yaml.")


@app.command()
def boards(
    top: int = typer.Option(200, help="Probe the N heaviest sponsors that have no verified board"),
    only: str = typer.Option(None, help="Limit to one employer slug"),
    category: str = typer.Option(None, help="Only this exempt_category, e.g. cap_subject"),
):
    """Find Greenhouse/Lever/Ashby boards by guessing tokens, identity-checked against the employer name."""
    from . import boards as boards_mod

    init_db()
    console.print(f"Probing Greenhouse/Lever/Ashby for {'1' if only else top} {category or ''} employer(s)...")
    found = boards_mod.discover_boards(top=top, only=only, category=category)
    table = Table("employer", "ats", "board", "board name", "open jobs")
    for h in sorted(found, key=lambda h: -h["jobs"])[:60]:
        table.add_row(h["slug"][:36], h["ats"], str(list(h["config"].values())[0]), h["board_name"][:30], str(h["jobs"]))
    console.print(table)
    console.print(f"[green]{len(found)}[/] employers now have a verified board.")


@app.command()
def jsonld(
    top: int = typer.Option(100, help="Try the N heaviest sponsors with no crawlable board"),
    only: str = typer.Option(None, help="Limit to one employer slug"),
):
    """Find self-hosted careers sites that publish schema.org JobPosting data (robots.txt respected)."""
    from . import boards as boards_mod

    init_db()
    found = boards_mod.discover_jsonld(top=top, only=only)
    for f in found:
        console.print(f"  [green]{f['slug']}[/]: {f['config']['base']} ({f['config'].get('org') or 'own domain'})")
    console.print(f"[green]{len(found)}[/] employers now crawlable through JobPosting data.")


@app.command()
def coverage(top: int = typer.Option(25, help="How many platforms to list")):
    """Rank job platforms by the H-1B filings of the employers on them, and show which we can crawl."""
    from sqlalchemy import case, func

    from . import connectors

    init_db()
    with session() as s:
        live = case((Employer.ats_verified_at.isnot(None), 1), else_=0)
        rows = (
            s.query(Employer.ats, func.count(), func.sum(live),
                    func.coalesce(func.sum(Employer.lca_count), 0),
                    func.coalesce(func.sum(case((Employer.ats_verified_at.isnot(None), Employer.lca_count), else_=0)), 0))
            .group_by(Employer.ats).all()
        )
        checked = s.query(Employer).filter(Employer.detected_at.isnot(None)).count()
        total = s.query(Employer).count()
    rows.sort(key=lambda r: r[3] - r[4], reverse=True)
    t = Table(title=f"Platforms by H-1B filings not yet crawlable ({checked:,} of {total:,} employers fingerprinted)")
    for col in ("platform", "connector", "employers", "crawlable", "filings", "filings not crawlable"):
        t.add_column(col, justify="left" if col in ("platform", "connector") else "right")
    for ats, n, ok, lca, lca_ok in rows[:top]:
        t.add_row(ats or "(none found)", "yes" if connectors.get(ats) else "no", f"{n:,}", f"{ok or 0:,}",
                  f"{lca:,}", f"{lca - lca_ok:,}")
    console.print(t)
    all_lca = sum(r[3] for r in rows) or 1
    console.print(f"Crawlable employers hold [green]{sum(r[4] for r in rows) / all_lca:.0%}[/] of all H-1B filings here.")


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
    category: str = typer.Option(None, help="Only this exempt_category, e.g. cap_subject"),
    detected: bool = typer.Option(False, help="Only Workday tenants found by `jobsmith detect` and not yet verified"),
):
    """Resolve live Workday endpoints, prioritizing the heaviest sponsors."""
    init_db()
    console.print(f"Probing Workday endpoints for top {top} {category or ''} sponsors (takes a few minutes)...")
    verified = registry.discover(only=only, top=None if only else top, category=category, detected=detected)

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
    limit: int = typer.Option(None, help="Max postings per employer (for testing; skips closed detection)"),
    workers: int = typer.Option(6, help="Employers crawled at once (one request in flight each)"),
):
    """Fetch postings from every verified employer and score them."""
    init_db()

    def show(r):
        slug, new, upd, err = r
        if err:
            console.print(f"  [red]{slug}[/]: {err}")
        else:
            console.print(f"  [green]{slug}[/]: {new} new, {upd} updated")

    ingest_mod.ingest_all(only=only, limit=limit, workers=workers, on_result=show)


@app.command()
def describe(limit: int = typer.Option(100, help="How many listing-only postings to read")):
    """Fetch descriptions for listing-only postings (unclear titles), best match first."""
    init_db()
    r = ingest_mod.describe_pending(limit)
    console.print(f"Described {r['described']} postings ({r['failed']} unavailable).")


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
            .filter(eligibility.eligible(), Job.relevance >= min_score)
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
        dq = s.query(Job).filter(~eligibility.eligible()).count()
        console.print(f"\n{len(rows)} shown · {total} crawled · {dq} ruled out by your work-authorization answers")


@app.command()
def tailor(job_id: int = typer.Argument(..., help="Job id from `jobsmith jobs`")):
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
def autofill(
    job_id: int = typer.Argument(..., help="Job id from `jobsmith jobs`"),
    submit: bool = typer.Option(None, "--submit/--review", help="Override the Settings submit mode"),
):
    """Open a job's application form in a browser, fill it, and stop for review (or submit)."""
    from . import autofill as autofill_mod

    init_db()
    res = autofill_mod.prepare(job_id, submit=submit)
    t = Table("field", "kind", "req", "value", "source", "review")
    for f in res["fields"]:
        v = f["value"] or ""
        t.add_row(f["label"][:60], f["kind"], "*" if f["required"] else "", v[:50], f["source"], "!" if f["needs_review"] else "")
    console.print(t)
    console.print(f"[bold]{res['status']}[/] — {res['detail']}")
    console.print(f"screenshot: {res['screenshot']}")


@app.command("autopilot")
def autopilot_cmd(once: bool = typer.Option(True, "--once/--loop", help="Run one cycle, or keep running")):
    """Sync the inbox, re-crawl due boards, and autofill the best new matches (within the daily cap)."""
    import time as _time

    from . import autopilot

    init_db()
    while True:
        r = autopilot.run_cycle(force=once)
        for line in r.get("log", []):
            console.print(f"  {line}")
        console.print(f"[green]cycle done[/]: {len(r.get('applied', []))} autofilled" + (f" ({r['skipped']})" if r.get("skipped") else ""))
        if once:
            break
        _time.sleep(60 * int(autopilot.status()["interval_minutes"]))


@app.command("inbox-rematch")
def inbox_rematch():
    """Re-check which application each stored email belongs to, with the current matching rules."""
    from . import inbox

    init_db()
    r = inbox.rematch()
    for c in r["changed"]:
        console.print(f"  {c['subject']!r}: job {c['from']} -> {c['to']}")
    console.print(f"Checked {r['checked']} emails; {len(r['changed'])} links changed.")


@app.command("inbox-sync")
def inbox_sync(days: int = typer.Option(30, help="How many days of mail to read")):
    """Read the application inbox: update the tracker from confirmations, interviews, rejections."""
    from . import inbox

    init_db()
    r = inbox.sync(days=days)
    console.print(f"{r['fetched']} emails read, {r['new']} new, {len(r['updated'])} tracker updates {r['by_kind']}")


@app.command()
def rescore():
    """Re-score every stored job against the current resume profiles (no network)."""
    init_db()
    n = ingest_mod.rescore_all()
    console.print(f"[green]Re-scored[/] {n} jobs.")


@app.command()
def geocode():
    """Resolve each employer's (city, state) to map coordinates, offline."""
    from . import geocode as geo

    init_db()
    hit = miss = 0
    with session() as s:
        for emp in s.query(Employer).all():
            coord = geo.geocode(emp.city, emp.state)
            if coord:
                emp.lat, emp.lng = coord
                hit += 1
            else:
                miss += 1
        s.commit()
    console.print(f"[green]Geocoded[/] {hit} employers to city coordinates; {miss} without a match.")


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
