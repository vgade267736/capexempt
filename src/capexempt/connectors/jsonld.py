"""Self-hosted careers sites, read through schema.org JobPosting JSON-LD.

Employers that run their own careers site (or an ATS with no connector here)
usually still publish each job page's data as JSON-LD, because that is what
gets a posting into Google's job search. So one connector covers many sites:

  1. find job URLs: the sitemaps `robots.txt` lists (or the usual sitemap
     paths), else same-host links on the careers page
  2. read each job page's `<script type="application/ld+json">` JobPosting:
     title, description, location, date posted, valid-through

Rules this connector keeps:

- robots.txt is obeyed for every URL, including Crawl-delay. A site that
  disallows us gets nothing fetched, however useful its data.
- The page fetch is the expensive part (one request per job, no listing API),
  so titles are screened from the URL slug first, known postings are never
  refetched, and one crawl reads at most MAX_PAGES pages per site; the rest
  wait for the next crawl.
- Identity: a JobPosting's `hiringOrganization` must match the employer (or
  the site must be on the employer's own domain) before a site is accepted.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from ..robots import Robots
from .base import Connector, Postings, RawJob, html_to_text

UA = "capexempt/0.1 (personal job-search tool)"
HEADERS = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml"}
MAX_PAGES = 300          # job pages read per site per crawl
MAX_SITEMAPS = 25        # sitemap files followed (index -> children)
DEFAULT_DELAY = 1.0      # seconds between requests to one site, unless robots asks for more
# A job-ish word anywhere in the path (/jobs/, /jobdetails/, /career-opportunities/),
# plus an id-like tail (number, req code, UUID) so category pages don't count.
_JOB_URL = re.compile(r"(job|career|position|posting|opening|requisition|vacanc|opportunit)", re.I)
# Pages that mention careers but aren't postings ("...-career-fair" events).
_NOT_JOB = re.compile(r"/(events?|eventdetails|blogs?|news|stor(y|ies)|articles?|press|insights?)/", re.I)
_ID_TAIL = re.compile(r"[/_-](\d{3,}|[A-Z]{1,4}-?\d{3,}|[0-9a-f]{8,})(?:[/?#.]|$)", re.I)


class _Site:
    """robots.txt rules and polite pacing for one host."""

    def __init__(self, client: httpx.Client, base: str):
        self.client, self.base = client, base
        try:
            r = client.get(urljoin(base, "/robots.txt"), timeout=15)
            # No robots.txt (4xx) means no restrictions, per RFC 9309.
            text = r.text if r.status_code == 200 else ""
        except httpx.HTTPError:
            text = ""
        self.robots = Robots(text, UA)
        self.sitemaps = self.robots.sitemaps
        self.delay = max(DEFAULT_DELAY, float(self.robots.crawl_delay or 0))
        self._last = 0.0

    def allowed(self, url: str) -> bool:
        return self.robots.allowed(url)

    def get(self, url: str) -> httpx.Response | None:
        return self.request("GET", url)

    def post(self, url: str, **kw) -> httpx.Response | None:
        return self.request("POST", url, **kw)

    def request(self, method: str, url: str, **kw) -> httpx.Response | None:
        if not self.allowed(url):
            return None
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        try:
            return self.client.request(method, url, timeout=20, **kw)
        except httpx.HTTPError:
            return None


def _sitemap_urls(site: _Site, roots: list[str]) -> list[str]:
    """Job-looking page URLs from sitemaps (following one level of index)."""
    queue, seen_maps, urls = list(dict.fromkeys(roots)), set(), []
    while queue and len(seen_maps) < MAX_SITEMAPS:
        sm = queue.pop(0)
        if sm in seen_maps:
            continue
        seen_maps.add(sm)
        r = site.get(sm)
        if not r or r.status_code != 200 or "<" not in r.text[:200]:
            continue
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
        # Only pages on the sitemap's own site, and never a test environment:
        # Bank of America's lists postings on `careers-sit1`.
        locs = [u for u in locs if _same_site(u, str(r.url))]
        if "<sitemapindex" in r.text[:2000]:
            # Prefer child sitemaps that look job-related.
            locs.sort(key=lambda u: 0 if re.search(r"job|career|posting|position", u, re.I) else 1)
            queue.extend(locs)
        else:
            urls.extend(u for u in locs if _looks_like_job(u))
    return _ranked(urls)


_TEST_HOST = re.compile(r"(^|[.-])(sit|uat|dev|test|qa|stag(e|ing)|preprod|sandbox)\d*([.-]|$)", re.I)


def _same_site(url: str, other: str) -> bool:
    host = urlparse(url).netloc.lower()
    reg = lambda h: ".".join(h.split(".")[-2:])
    return bool(host) and reg(host) == reg(urlparse(other).netloc.lower()) and not _TEST_HOST.search(host.split(".")[0])


def _looks_like_job(u: str) -> bool:
    path = urlparse(u).path
    return bool(_JOB_URL.search(path) and _ID_TAIL.search(path + "/") and not _NOT_JOB.search(path))


def _ranked(urls: list[str]) -> list[str]:
    """Paths that say "job" first: they are postings far more often than
    ones that only say "career" or "opportunity"."""
    urls = list(dict.fromkeys(urls))
    return sorted(urls, key=lambda u: 0 if re.search(r"job", urlparse(u).path, re.I) else 1)


def _page_links(site: _Site, page_url: str) -> list[str]:
    r = site.get(page_url)
    if not r or r.status_code != 200:
        return []
    host = urlparse(page_url).netloc
    out = []
    for a in BeautifulSoup(r.text, "html.parser").find_all("a", href=True):
        u = urljoin(page_url, a["href"]).split("#")[0]
        p = urlparse(u)
        if p.netloc == host and _looks_like_job(u):
            out.append(u)
    return _ranked(out)


def _job_postings(html: str) -> list[dict]:
    """Every JobPosting object in a page's JSON-LD (top level, lists, @graph)."""
    found = []
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (ValueError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                t = item.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    found.append(item)
                stack.extend(item.get("@graph") or [])
            elif isinstance(item, list):
                stack.extend(item)
    return found


def _location(jp: dict) -> tuple[str | None, bool]:
    remote = str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE"
    locs = jp.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts = []
    for loc in locs:
        addr = (loc or {}).get("address") or {}
        if isinstance(addr, str):
            parts.append(addr)
            continue
        bits = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
        bits = [b.get("name") if isinstance(b, dict) else b for b in bits]
        s = ", ".join(str(b) for b in bits if b)
        if s:
            parts.append(s)
    text = " / ".join(dict.fromkeys(parts))[:300] or None
    return text, remote or "remote" in (text or "").lower()


def _title_from_slug(url: str) -> str:
    """A best guess at the title from the URL, for screening before a fetch:
    /jobs/12345/senior-software-engineer -> "senior software engineer"."""
    segs = [s for s in urlparse(url).path.split("/") if s]
    words = max(segs, key=lambda s: sum(c.isalpha() for c in s), default="")
    return re.sub(r"[-_+]+", " ", re.sub(r"\d{3,}", " ", words)).strip()


# Schema.org fields some sites (Meta) use for most of the posting, with only a
# summary left in `description`.
_EXTRA_FIELDS = [("responsibilities", "Responsibilities"), ("qualifications", "Qualifications"),
                 ("skills", "Skills"), ("experienceRequirements", "Experience"),
                 ("educationRequirements", "Education")]


def _description(jp: dict) -> str:
    text = html_to_text(jp.get("description")) or ""
    for key, label in _EXTRA_FIELDS:
        v = jp.get(key)
        if isinstance(v, list):
            v = "\n".join(str(x) for x in v if isinstance(x, str))
        if isinstance(v, str) and v.strip():
            part = html_to_text(v) or ""
            if part and part[:80] not in text:
                text += f"\n\n{label}:\n{part}"
    return text.strip()


def _iso_date(v) -> str | None:
    """datePosted should be ISO 8601, but US sites often send 12/6/2026."""
    s = str(v or "").strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else (s or None)


def _org_name(jp: dict) -> str:
    org = jp.get("hiringOrganization") or {}
    return (org.get("name") if isinstance(org, dict) else str(org)) or ""


_ORG_STOP = {"the", "of", "and", "inc", "llc", "corp", "corporation", "company", "co", "careers", "career", "jobs",
             "trustees", "university", "group", "services", "health", "systems", "center", "school"}


def _related(org: str, employer: str, domain: str) -> bool:
    """Whether a posting's hiringOrganization can be this employer under
    another name: "Lilly" for Eli Lilly and Company, "HPE" on hpe.com, "CVS
    Health" on cvshealth.com. No org at all counts too. "AtkinsRéalis" on
    careers.bu.edu does not: that is a career-services board for students."""
    words = lambda t: {w for w in re.findall(r"[a-z0-9]+", (t or "").lower().replace("'", "")) if w not in _ORG_STOP}
    o = words(org)
    if not o:
        return True
    stem = (domain or "").split(".")[0]
    joined = "".join(re.findall(r"[a-z0-9]+", org.lower().replace("'", "")))
    by_domain = len(stem) >= 3 and (stem in o or joined.startswith(stem) or stem.startswith(joined))
    return bool(o & words(employer)) or by_domain


class JsonLdConnector(Connector):
    name = "jsonld"

    def _site(self, client, config) -> _Site:
        return _Site(client, config["base"])

    def resolve(self, config: dict, employer: dict) -> dict | None:
        """Find a careers site that publishes JobPosting JSON-LD for this
        employer. Tries the detected careers page's host, then the usual
        careers/jobs hosts on the employer's own domain."""
        from ..boards import names_match

        domain = (employer.get("domain") or "").lower().removeprefix("www.")
        starts = [config.get("start")] if config.get("start") else []
        if domain:
            starts += [f"https://careers.{domain}/", f"https://jobs.{domain}/", f"https://{domain}/careers"]
        with httpx.Client(headers=HEADERS, follow_redirects=True) as client:
            for start in dict.fromkeys(s for s in starts if s):
                p = urlparse(start)
                base = f"{p.scheme}://{p.netloc}"
                site = _Site(client, base)
                if not site.allowed(start):
                    continue
                maps = site.sitemaps or [urljoin(base, "/sitemap.xml")]
                urls = _sitemap_urls(site, maps) or _page_links(site, start)
                for u in urls[:5]:
                    r = site.get(u)
                    if not r or r.status_code != 200:
                        continue
                    jps = _job_postings(r.text)
                    if not jps:
                        continue
                    org = _org_name(jps[0])
                    own_domain = bool(domain) and (urlparse(str(r.url)).netloc.endswith(domain))
                    # The employer's own domain vouches for a site only when
                    # the postings don't name someone else: a university's
                    # career-services site (careers.bu.edu) lists other
                    # companies' jobs.
                    if names_match(org, employer.get("name", ""), partial=True) or (own_domain and _related(org, employer.get("name", ""), domain)):
                        return {"base": base, "start": start, "sitemaps": maps if urls else [], "org": org}
                    break  # this site's postings belong to someone else
        return None

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> Postings:
        result = Postings()
        with httpx.Client(headers=HEADERS, follow_redirects=True) as client:
            site = self._site(client, config)
            urls = self._urls(site, config)
            # A limit counts postings returned, with slack for pages that turn
            # out not to be postings (Google's sitemap opens with Waymo's).
            pages = min(MAX_PAGES, limit * 3 + 2) if limit else MAX_PAGES
            budget = pages
            for url in urls:
                guess = _title_from_slug(url)
                job = RawJob(external_id=url[:200], title=guess.title() or url, url=url)
                if prescreen and guess and not prescreen(guess):
                    continue
                if known and job.external_id in known:
                    job.extra["known"] = True
                    result.append(job)
                    continue
                if describe and guess and not describe(guess):
                    job.extra["listing_only"] = True
                    result.append(job)
                    continue
                if not descriptions:
                    result.append(job)
                    continue
                if budget <= 0:
                    # Not reached this crawl: the listing is incomplete, so
                    # closed-posting detection must not run on it.
                    result.truncated, result.note = True, f"read {pages} pages; the rest next crawl"
                    continue
                budget -= 1
                if self._read(site, job):
                    result.append(job)
                    if limit and len(result) >= limit:
                        result.truncated, result.note = True, f"stopped at limit {limit}"
                        break
        return result

    def _urls(self, site: _Site, config: dict) -> list[str]:
        """Posting URLs, most likely jobs first. Subclasses for one known
        site (Apple, Google) replace this and `_read`."""
        maps = config.get("sitemaps") or site.sitemaps
        urls = _sitemap_urls(site, maps) if maps else []
        if not urls and config.get("start"):
            urls = _page_links(site, config["start"])
        return urls

    def _read(self, site: _Site, job: RawJob) -> bool:
        r = site.get(job.url)
        if not r or r.status_code != 200:
            return False
        jps = _job_postings(r.text)
        if not jps:
            return False
        jp = jps[0]
        valid = str(jp.get("validThrough") or "")[:10]
        if valid and valid < time.strftime("%Y-%m-%d"):
            return False  # the page says it has expired
        job.title = (jp.get("title") or job.title or "").strip()
        job.description = _description(jp)
        job.location, job.remote = _location(jp)
        job.posted_on = _iso_date(jp.get("datePosted"))
        job.extra["org"] = _org_name(jp)
        return bool(job.title)

    def fetch_one(self, config: dict, url: str, external_id: str | None = None) -> RawJob | None:
        with httpx.Client(headers=HEADERS, follow_redirects=True) as client:
            site = self._site(client, config)
            job = RawJob(external_id=(external_id or url)[:200], title="", url=url)
            return job if self._read(site, job) and job.description else None
