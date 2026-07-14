"""Detect which ATS an employer actually runs, by watching a real browser.

Careers pages are JS-rendered marketing shells: `careers.harvard.edu` contains no
ATS fingerprint in its HTML, and guessing Workday tenant/site slugs from an
employer's name is how you end up crawling a wealth-management firm's job board
(see registry.tenant_guesses).

So we stop guessing and observe. Load the careers page in Chromium, click through
to the job search, and watch the network. A Workday SPA cannot render without
calling `/wday/cxs/{tenant}/{site}/jobs` — which hands us the tenant and slug
exactly, no inference. Every major ATS gives itself away the same way.
"""

from __future__ import annotations

import re
import socket
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse
from dataclasses import dataclass, field

from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from .db import Employer, session

# Where a careers page tends to live, relative to the employer's main domain.
CAREERS_PATHS = [
    "https://careers.{d}",
    "https://jobs.{d}",
    "https://{d}/careers",
    "https://{d}/jobs",
    "https://hr.{d}/jobs",
    "https://employment.{d}",
    "https://www.{d}/careers",
    "https://hr.{d}/careers",
    "https://jobs.{d}/careers",
    "https://{d}/employment",
    "https://careers.{d}/jobs",
]

# Link text that leads from a careers landing page into the actual job search.
SEARCH_LINK = re.compile(
    r"search (?:for )?jobs|view (?:all )?(?:open )?(?:jobs|positions|openings)|"
    r"job (?:search|openings|opportunities)|current openings|apply now|"
    r"browse jobs|all openings|staff positions|search openings",
    re.I,
)


# Vendor-generic hostnames that are never a specific employer's tenant.
# "dossier.interfolio.com" is Interfolio's own product site, and it appears as a
# footer link on pages that have nothing to do with Interfolio — trusting it made
# JHU (a Workday shop) come back as an Interfolio employer.
GENERIC_TENANTS = {
    "dossier", "www", "careers", "career", "jobs", "job", "apply", "help",
    "support", "about", "home", "search", "info", "docs", "blog", "product",
}


@dataclass
class Detection:
    ats: str | None = None
    config: dict = field(default_factory=dict)
    evidence: str | None = None
    # "network" = the page actually called this endpoint to render itself.
    # "link"    = we only saw it in an <a href>, which may be a footer/vendor link.
    source: str = "link"

    @property
    def rank(self) -> tuple:
        ident = next((v for k, v in self.config.items() if k in ("tenant", "company", "board")), None)
        return (
            self.source == "network",          # what the page really uses wins
            bool(ident) and ident not in GENERIC_TENANTS,
            bool(self.config),
        )


def _from_url(url: str) -> Detection | None:
    """Fingerprint a single network request URL. This is the whole trick: the
    endpoint an ATS calls contains the identifiers we'd otherwise have to guess."""

    # Workday: .../wday/cxs/{tenant}/{site}/jobs on {tenant}.{host}.myworkdayjobs.com
    m = re.search(
        r"https://([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/wday/cxs/([\w-]+)/([\w%-]+)/jobs",
        url,
    )
    if m:
        return Detection(
            "workday",
            {"tenant": m.group(3), "site": m.group(4), "host": m.group(2)},
            url,
        )

    m = re.search(r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)", url) or re.search(
        r"job-boards\.greenhouse\.io/([\w-]+)", url
    )
    if m:
        return Detection("greenhouse", {"board": m.group(1)}, url)

    m = re.search(r"api\.lever\.co/v\d/postings/([\w.-]+)", url) or re.search(
        r"jobs\.lever\.co/([\w.-]+)", url
    )
    if m:
        return Detection("lever", {"company": m.group(1)}, url)

    # SmartRecruiters — Harvard, among others. Easy to miss: it often shows up
    # only as an <a href>, never as an XHR.
    m = re.search(
        r"jobs\.smartrecruiters\.com/(?:[\w-]*/)?([\w-]+)|api\.smartrecruiters\.com/v1/companies/([\w-]+)|"
        r"careers\.smartrecruiters\.com/([\w-]+)",
        url,
    )
    if m:
        return Detection("smartrecruiters", {"company": next(g for g in m.groups() if g)}, url)

    m = re.search(r"https://([\w-]+)\.icims\.com", url)
    if m:
        return Detection("icims", {"tenant": m.group(1)}, url)

    m = re.search(r"https://([\w-]+)\.taleo\.net", url)
    if m:
        return Detection("taleo", {"tenant": m.group(1)}, url)

    # SuccessFactors serves static assets from rmkcdn.successfactors.com, which
    # is not anybody's tenant. The real identifier is the `company` query param —
    # but a self-hosted RMK site (jobs.ornl.gov) may only ever reveal the CDN, and
    # "SuccessFactors, tenant unknown" still beats "no idea".
    if "successfactors" in url:
        cfg = {}
        company = re.search(r"[?&]company=([\w-]+)", url)
        host = re.search(r"https://([\w-]+)\.successfactors\.(?:com|eu)", url)
        if company:
            cfg["company"] = company.group(1)
        if host and host.group(1) != "rmkcdn":
            cfg["host"] = host.group(1)
        return Detection("successfactors", cfg, url)

    m = re.search(
        r"https://([\w-]+)\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([\w%-]+)", url
    )
    if m and m.group(2) and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", m.group(2)):
        # A Workday careers link without the API call still names tenant + site,
        # as long as we skip the optional /en-US/ locale segment.
        return Detection("workday", {"tenant": m.group(1), "site": m.group(2)}, url)

    m = re.search(r"([\w-]+)\.applytojob\.com|([\w-]+)\.workable\.com|([\w-]+)\.jobvite\.com", url)
    if m:
        plat = "workable" if "workable" in url else ("jobvite" if "jobvite" in url else "jazzhr")
        return Detection(plat, {"tenant": next(g for g in m.groups() if g)}, url)

    m = re.search(r"https://([\w-]+)\.peopleadmin\.com", url)
    if m:
        return Detection("peopleadmin", {"tenant": m.group(1)}, url)

    m = re.search(r"https://([\w-]+)\.interfolio\.com|apply\.interfolio\.com/(\d+)", url)
    if m:
        return Detection("interfolio", {"tenant": m.group(1) or m.group(2)}, url)

    m = re.search(r"https://([\w-]+)\.pageuppeople\.com", url)
    if m:
        return Detection("pageup", {"tenant": m.group(1)}, url)

    m = re.search(r"https://([\w-]+)\.csod\.com", url)
    if m:
        return Detection("cornerstone", {"tenant": m.group(1)}, url)

    m = re.search(r"https://([\w-]+)\.jobs\.brassring\.com|brassring", url)
    if m:
        return Detection("brassring", {}, url)

    m = re.search(r"oraclecloud\.com/hcmUI|/hcmRestApi/", url)
    if m:
        return Detection("oracle", {}, url)

    m = re.search(r"https://([\w-]+)\.recruitee\.com|([\w-]+)\.ashbyhq\.com", url)
    if m:
        return Detection("ashby", {"tenant": m.group(1) or m.group(2)}, url)

    m = re.search(r"https://([\w-]+)\.avature\.net", url)
    if m:
        return Detection("avature", {"tenant": m.group(1)}, url)

    if re.search(r"phenompeople\.com|/widgets\?|cdn\.phenompeople", url):
        return Detection("phenom", {}, url)

    return None


def _sniff(page, seen: list[Detection]) -> None:
    def note(url: str) -> None:
        d = _from_url(url)
        if d:
            d.source = "network"
            seen.append(d)

    page.on("request", lambda r: note(r.url))
    page.on("response", lambda r: note(r.url))


def resolves(url: str) -> bool:
    """Does this hostname exist? Most careers-URL guesses are NXDOMAIN
    (careers.cornell.edu doesn't exist), and letting the browser discover that
    costs a full navigation timeout each time. A DNS lookup costs milliseconds."""
    host = urlparse(url).hostname
    if not host:
        return False
    try:
        socket.getaddrinfo(host, 443)
        return True
    except OSError:
        return False


def detect_for(domain: str, browser, timeout_ms: int = 12000) -> Detection:
    """Find the careers page for a domain and identify the ATS behind it."""
    seen: list[Detection] = []
    ctx = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    )
    page = ctx.new_page()
    _sniff(page, seen)

    def scan_links() -> None:
        """Fingerprint every <a href> on the page.

        Some platforms never make an XHR we can see — Harvard's SmartRecruiters
        board is reachable only as a plain link. Network sniffing alone misses
        these entirely.
        """
        try:
            hrefs = page.eval_on_selector_all("a", "els => els.map(e => e.href)")
        except Exception:
            return
        for h in hrefs:
            d = _from_url(h or "")
            if d:
                seen.append(d)

    def visit(url: str) -> bool:
        """Load a page, let its scripts run, and fingerprint what it touches."""
        try:
            page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        except Exception:
            return False
        page.wait_for_timeout(2500)  # let the SPA make its API calls
        scan_links()
        if seen:
            return True

        # A landing page with no ATS traffic: follow the links into the real job
        # search, which is where the ATS actually lives.
        try:
            hrefs = page.eval_on_selector_all(
                "a",
                "els => els.filter(e => /job|career|opening|position|vacanc/i"
                ".test(e.innerText + ' ' + e.href)).map(e => e.href)",
            )
        except Exception:
            hrefs = []

        for h in list(dict.fromkeys(hrefs))[:5]:
            if h == page.url or h.startswith("mailto:") or "#" in h[-30:]:
                continue
            try:
                page.goto(h, timeout=12000, wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                scan_links()
            except Exception:
                continue
            if seen:
                break
        return bool(seen)

    try:
        for tpl in CAREERS_PATHS:
            url = tpl.format(d=domain)
            if not resolves(url):
                continue
            if visit(url):
                break

        # Cornell has no careers.* or jobs.* host at all, so the guessed URLs all
        # miss. Fall back to the homepage and follow whatever it calls its own
        # careers link — the employer always knows where their jobs live.
        if not seen:
            try:
                page.goto(f"https://{domain}", timeout=timeout_ms, wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                hrefs = page.eval_on_selector_all(
                    "a",
                    "els => els.filter(e => /career|job|employment|work.with.us|join.us/i"
                    ".test(e.innerText + ' ' + e.href)).map(e => e.href)",
                )
            except Exception:
                hrefs = []
            for h in list(dict.fromkeys(hrefs))[:4]:
                if visit(h):
                    break
    finally:
        try:
            ctx.close()
        except Exception:
            pass

    # Drop hits whose only identifier is a vendor-generic hostname.
    seen = [
        d for d in seen
        if not (
            d.source == "link"
            and (d.config.get("tenant") or "") in GENERIC_TENANTS
        )
    ]
    if not seen:
        return Detection()
    seen.sort(key=lambda d: d.rank, reverse=True)
    return seen[0]


def detect_all(top: int = 100, workers: int = 4, only: str | None = None) -> list[dict]:
    """Fingerprint the ATS for employers we can't already crawl."""
    with session() as s:
        q = s.query(Employer).filter(Employer.domain.isnot(None))
        if only:
            q = q.filter(Employer.slug == only)
        else:
            q = q.filter(Employer.ats_verified_at.is_(None))
            q = q.order_by(Employer.lca_count.desc().nullslast()).limit(top)
        targets = [{"id": e.id, "slug": e.slug, "domain": e.domain} for e in q.all()]

    results: list[dict] = []

    def work(batch: list[dict]) -> list[dict]:
        out = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--no-sandbox"])
            for t in batch:
                try:
                    d = detect_for(t["domain"], browser)
                except Exception:
                    d = Detection()
                out.append({**t, "ats": d.ats, "config": d.config, "evidence": d.evidence})
            browser.close()
        return out

    # One browser per worker, reused across a slice of employers — launching
    # Chromium per employer would dominate the runtime.
    chunks = [targets[i::workers] for i in range(workers)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(work, c) for c in chunks if c]
        for f in as_completed(futures):
            results.extend(f.result())

    with session() as s:
        for r in results:
            if not r["ats"]:
                continue
            emp = s.get(Employer, r["id"])
            emp.ats = r["ats"]
            emp.ats_config = r["config"]
            emp.notes = (emp.notes or "") + f" [ats detected: {r['evidence'][:120]}]"
        s.commit()

    return results
