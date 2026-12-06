# jobsmith

An open-source job-application agent that runs on your own computer. Tell it which
companies you want to work at; it finds their job boards, ranks every opening against your
profile, tailors your resume, fills in the application forms, and tracks the replies in
your inbox. Nothing is submitted until you've reviewed it (unless you turn that off).

- **Any company.** Add companies by name or careers-page URL; jobsmith finds their
  Greenhouse, Lever, Ashby, Workday, Oracle, iCIMS, Taleo, SmartRecruiters or other job
  board, or reads the JobPosting data on their own careers site.
- **Ranked for you.** Each posting is scored against your target roles and skills, and
  postings whose stated restrictions rule you out (based on your own work-authorization
  answers) are hidden.
- **Applies for you.** An autofill agent fills real application forms from your profile
  and a bank of your answers, and stops for review before submitting.
- **Tracks replies.** Connect Gmail (Google sign-in, read-only) or any IMAP inbox, and
  confirmations, interview invites, assessments and rejections move your applications
  forward on their own.
- **Visa sponsorship as a filter.** If you need an H-1B, import the Department of Labor's
  public filing data to see which companies sponsor, how often and at what pay, and which
  are cap-exempt (universities, research nonprofits, national labs: no lottery).

Your profile, resumes, applications and email stay in a local database, and the AI model
is one you choose, with your own API key.

> **Status:** works end to end for one person on their own machine. It is not a hosted
> service. H-1B classifications are inferences to check, not legal advice: USCIS decides
> cap-exempt status for each petition.

## Self-hosting quick start

You need [Docker](https://docs.docker.com/get-docker/) (Docker Desktop on macOS or
Windows), about 6 GB of disk, and an API key for one AI provider (Anthropic, OpenAI,
Google Gemini or OpenRouter, which has free models).

1. **Start it.**
   ```bash
   git clone https://github.com/vgade267736/jobsmith.git && cd jobsmith
   docker compose up -d --build        # first build takes 10-15 minutes (Chromium, fonts)
   ```
   The dashboard is at <http://localhost:3000>. If a port is taken, pick others:
   `JOBSMITH_PORT=3100 JOBSMITH_API_PORT=8100 JOBSMITH_DB_PORT=5440 docker compose up -d`.
   Everything listens on `127.0.0.1` only (see [SECURITY.md](SECURITY.md)).

2. **Set yourself up** at <http://localhost:3000/onboarding>: upload your resume, pick target
   roles, answer the work-authorization questions, and add your AI provider key under
   **Settings**.

3. **Add the companies you want to work at.** On the **Companies** page, type a name (and
   optionally its careers page URL); jobsmith finds the job board and fetches the openings.
   Or from the command line:
   ```bash
   docker compose run --rm app jobsmith add-company "Stripe"
   docker compose run --rm app jobsmith add-company "Acme" --url https://acme.com/careers
   docker compose run --rm app jobsmith import-companies data/companies.txt   # one per line, or "Name, URL"
   ```

4. **Apply.** **Jobs** lists the openings ranked for you; **Applications** tracks each one;
   **Inbox** shows the replies once you connect your email in **Settings** (Gmail via
   Google sign-in, or IMAP). **Autopilot** (Settings) can re-crawl and prepare applications
   on a schedule; by default each one waits for your review before it is submitted.

### Optional: H-1B sponsor data (for visa seekers)

To see which employers sponsor H-1B visas, and which are cap-exempt, load the Department
of Labor's public filing data. dol.gov doesn't allow automated downloads, so get the file
in your browser: open the OFLC [Performance Data page](https://www.dol.gov/agencies/eta/foreign-labor/performance),
download the latest **LCA Disclosure Data** file (`LCA_Disclosure_Data_FY2026_Q1.xlsx` or
newer; a few hundred MB), and put it in `data/`. Then:

```bash
docker compose run --rm app jobsmith import-lca data/LCA_Disclosure_Data_FY2026_Q1.xlsx
docker compose run --rm app jobsmith seed                  # curated overlay: known job boards, clearance flags
docker compose run --rm app jobsmith domains               # find sponsors' websites (DOL data has none)
docker compose run --rm app jobsmith boards --top 1000     # Greenhouse / Lever / Ashby boards, by name
docker compose run --rm app jobsmith detect --top 1500     # fingerprint each careers site's platform
docker compose run --rm app jobsmith discover --detected   # verify the Workday sites found
docker compose run --rm app jobsmith verify                # verify the other platforms found
docker compose run --rm app jobsmith jsonld --top 300      # careers sites publishing JobPosting data
docker compose run --rm app jobsmith crawl                 # fetch and score postings
```

The **Jobs** page then offers **Sponsors H-1B** and **Cap-exempt** filters; if your
onboarding answers say you need sponsorship, it starts on sponsors. Re-run `import-lca`
each quarter (pass several quarters at once to widen it).

Other commands:

```bash
docker compose run --rm app jobsmith crawl       # re-fetch every company's jobs
docker compose run --rm app jobsmith coverage    # which job platforms hold the uncrawlable companies
docker compose run --rm app jobsmith rescore     # after changing a profile's targets or skills
docker compose run --rm app jobsmith describe    # read descriptions for listing-only postings
docker compose run --rm app jobsmith inbox-sync  # check the application inbox now
docker compose run --rm app jobsmith --help      # everything else
```

## Responsible use

This tool fills in job applications for you, so it is built to behave like a careful person,
not a bot farm:

- **You review before anything is submitted** unless you switch submit mode to automatic,
  and even then anything uncertain waits for you.
- It **never solves CAPTCHAs or gets around bot checks**: a site that challenges it is left
  for you to apply on directly. It identifies itself honestly (`jobsmith/0.1`) and obeys
  `robots.txt`.
- Crawling is paced per site, and refusals (429s, Cloudflare challenges) back it off for a day.
- Creating accounts on job sites (Workday) is opt-in. Some sites' terms forbid automated
  applications or sign-ups; you are responsible for using it within the terms of the sites
  you apply to.
- With Gmail connected, it keeps only job-related mail and never changes your mailbox.
- Never apply to a job you wouldn't apply to by hand: answers are drafted from your own
  facts, and nothing it writes should claim experience you don't have.

## How it works

**Where companies come from.** Three ways in, all feeding the same pipeline (find the job
board, verify it, crawl it):

- **Companies you add** (`add-company`, `import-companies`, or the Companies page). Setup
  tries the cheapest evidence first: the careers URL itself when it is already a job-board
  address (boards.greenhouse.io/acme, acme.wd5.myworkdayjobs.com/...); then a Greenhouse,
  Lever or Ashby board found by name; then the careers page over plain HTTP (where it
  redirects, what it links to); then schema.org JobPosting data on the company's own site;
  and, on request, a real browser watching the page's network traffic. Whatever is found
  must pass the same check as everywhere else: a real fetch returns postings, and the
  board is identity-checked against the company. Each step fails soft, so a network hiccup
  in one moves on to the next. A company whose board can't be found is kept, with a note
  saying what was tried; adding its careers URL usually fixes it.
- **H-1B filing data** (optional, `import-lca`), below.
- **The curated seed** (`data/employers.yaml`, `seed`): known job boards for large
  employers whose sites need special handling (Amazon, Apple, Google), and clearance flags.

**Work-authorization indicators.** Every description is read for what it says about who
can be hired (`relevance.work_auth_signals`): sponsorship offered, no sponsorship, US
citizens only, citizens *or* permanent residents (export-control "U.S. person" wording),
and security clearance required. Job cards and company pages show these next to what's
known about the employer: its H-1B filing record, cap-exempt status, and whether it's a lab
whose technical roles usually need a clearance. The patterns were checked against ~21,700
real postings, and the checks catch the traps found there:

- "must be a U.S. citizen or national, U.S. permanent resident…" (597 postings) admits
  green-card holders, so it is *not* "citizens only";
- "WGU is not able to provide visa sponsorship" is a refusal, though it contains "provide
  visa sponsorship", and "Sponsorship Available: No" is a structured field;
- "without sponsorship for an export license" (Cloudflare) is about export licensing;
- a clearance in a wish list ("it would be impressive if you have… active TS/SCI") is a
  bonus, not a requirement.

**Eligibility comes from your own answers** (`eligibility.py`). A posting can state several
restrictions; all are recorded, and which ones hide it depends on the user:

| You | Hidden by |
|---|---|
| need sponsorship | no sponsorship, citizens only, citizens or green card, clearance |
| hold a temporary visa basis (OPT, H-1B…) | citizens only, citizens or green card, clearance |
| are a green-card holder | citizens only, clearance |
| are a US citizen | nothing |

**Show ruled-out** brings those postings back into the feed, marked ✕ (so the meaning
never rests on color alone), and their Apply button becomes "Rules you out". The agent
itself refuses to apply to any posting whose restrictions exclude the user, whatever the
dashboard sends. `jobsmith rescore` re-reads every stored description, so a rule change
reaches postings already crawled.

### H-1B sponsors and cap-exempt employers

**There is no authoritative list of cap-exempt employers.** USCIS decides exemption
per-petition, not from a published registry. So the employer table is a *classifier* with an
evidence trail, not a lookup — every employer carries a category (the four prongs of
8 CFR 214.2(h)(8)(iii)(F)), a confidence score, and the reasoning behind both.

Two sources are layered:

- **DOL LCA disclosure data** (`import-lca`). Every H-1B petition starts with a Labor
  Condition Application, and OFLC publishes all of them quarterly as public-domain
  spreadsheets. Aggregated per employer, they give who sponsors, how often (certified
  H-1B LCAs), at what pay (median annualized wage), and in which industry (six-digit NAICS).
  An employer that is cap-exempt on paper but has never filed an LCA is a dead end; this is
  the field that separates the two. Cap-exempt status is inferred from the NAICS code *and*
  the name, because the code alone over-claims: NAICS 5417 (R&D) is mostly for-profit firms,
  and a hospital (622) is exempt only when affiliated with a university. So a college needs
  6113 or a university name; a research organization needs 5417, a research-institute name
  and no "Inc."/"LLC"; a hospital needs an academic name; K-12 districts are cap-subject.
  Everything else is `cap_subject`. The heaviest 3,000 sponsors are imported, plus every
  cap-exempt one however small. DOL has no website field, so `jobsmith domains` guesses each
  employer's domain and accepts it only if that site's own homepage names the employer.
  Measured against 300 known domains, about 97% of the domains it set were right, and it found one
  for about a third (missing beats wrong: allen.com is not the Allen Institute).
- **`data/employers.yaml`** (`seed`) — a hand-curated overlay carrying what the data doesn't
  know: domains and known ATS endpoints for major employers, and the `citizenship_risk` flag
  for labs like Sandia and Lincoln Lab, where cap-exempt status is irrelevant because the
  work needs a clearance. A curated classification is never overwritten by an import.

**Jobs come from ATS APIs, not scraping.** These employers don't have a "company website"
application separate from their ATS — `jobs.yale.edu` *is* Workday with a Yale header, and the
apply URL we capture is the real one a human would reach. So the coverage question isn't
"ATS vs. own site", it's *which ATS*. Fingerprinting the top ~150 sponsors turned up a long
tail: Workday dominates (~94), then iCIMS, Oracle, Taleo, SuccessFactors, Cornerstone,
SmartRecruiters, Phenom, PeopleAdmin, Avature, BrassRing. Connectors exist today for Workday,
SmartRecruiters, Greenhouse, Lever, **Oracle Recruiting Cloud, iCIMS and Cornerstone** — which
between them cover the great majority of the heaviest cap-exempt sponsors (Stanford, UCSF,
Pitt-scale med centers, UCLA, Princeton, PNNL). Taleo and SuccessFactors are detected and
queued. (Taleo turned out to have a JSON search behind its page and now has a connector;
SuccessFactors still doesn't.) That holds for universities. Among the large cap-subject sponsors, several of the biggest
(Amazon, Google, Apple, Meta) do run their own careers sites, which have their own
connectors now (see Coverage below).

Each of the newer connectors defeats a different anti-bot wrinkle. Oracle is embedded behind
the university's own domain, so we scrape the real `*.fa.*.oraclecloud.com` host and `CX_n`
site out of the careers page, then call its clean REST API. iCIMS ships in two generations:
the modern one backs its UI with a JSON API on the branded domain (`careers.pnnl.gov/api/jobs`,
descriptions inline), while the classic one is server-rendered HTML we parse directly.
Cornerstone gates its search API behind a per-session Bearer token the SPA mints client-side,
so we drive a headless browser once to capture the token and request template, then replay it
page by page over plain HTTP.

**`jobsmith detect` fingerprints the ATS by watching a real browser** (Chromium via Playwright).
Careers pages are JS-rendered shells with no fingerprint in their HTML, so we load the page,
follow it into the job search, and read the platform off the network traffic and links — a
Workday SPA can't render without calling `/wday/cxs/{tenant}/{site}/jobs`, which hands us the
exact tenant and slug instead of us guessing them. This is also how we learned Broad runs
Avature and Harvard runs SmartRecruiters, not the Workday the seed file assumed.

**Companies mostly post on Greenhouse, Lever or Ashby**, and each keys its public API on a
short board token that is almost always the domain root or the company name. So
`jobsmith boards` finds most of them with a few HTTP probes per employer, without a browser.
Every hit is identity-checked against the board's own display name: Greenhouse's board API
returns it, and Lever and Ashby board pages carry it in `<title>`. The match is on whole
words, never substrings, so "Meta" can't claim "Metabolon". A partial match ("Ramp Jobs" ~
"Ramp Business Corporation") is accepted only when the token came from the employer's own
domain. Otherwise a guessed `capital` board belonging to a company called Capital would
claim Capital One. Even a domain-derived token can collide. Greenhouse's `ramp` board
belongs to a one-job company called "RAMP", while Ramp's real board is on Ashby. So every
platform is probed, every board that passes the identity check is kept, and the winner is
the exact name match, or failing that the board with the most open jobs.

In practice (Dec 2026, top 2,400 sponsors imported): `jobsmith boards` found live, identity-checked
boards for 112 of 2,073 cap-subject employers (OpenAI, Stripe, Databricks, Datadog, Palantir...)
and Workday discovery found 57 more (Cisco, Visa, CrowdStrike, Medtronic...). The rest mostly
host jobs on their own sites (Amazon, Google, Microsoft, Apple) or on ATSes without a connector
here. When several legal entities resolve to one board ("Point72 LP" and "Point72 Asset
Management LP"), only the biggest sponsor owns it, so no posting is crawled twice.

**Re-crawls only pay for what's new.** Greenhouse, Lever and Ashby return a whole board
(descriptions included) in one request. Workday, Oracle, SmartRecruiters and classic iCIMS
need one more request per posting. So each connector is told which ids are already stored
with a description (`known`), and those postings skip that request. Re-crawling an
83-posting SmartRecruiters board went from 85 requests (29s) to 2 (0.8s). Stored postings
are prefetched in one query per employer, not one per posting.

**Workday's 2,000 cap.** One Workday query returns at most 2,000 postings and reports
`total` as exactly 2,000 when there are more. Past that offset it quietly serves early pages
again. Measured Dec 2026: Leidos reported 2,000 while its job-family facet summed to 2,331;
Michaels reported 2,000 of 3,938. The crawler reads the real size from the partitioning
facets (`jobFamilyGroup`, `timeType`…). A capped query is split by those facets, second
level if needed, and the slices are merged and de-duplicated. A crawl that still hits the
cap is marked **truncated**, and closed-posting detection skips it. Before any of that, a
server-side country facet keeps only US postings: the standard `locationCountry`, or a
tenant's own country facet. That alone cut Salesforce's listing from 1,522 postings and 77
requests to 571 and 30.

**Three-bucket title screen.** Before a description request, each title is a clear no
(dropped), a clear yes (described now) or unclear. Unclear titles are stored listing-only
and described later, by a background pass (`jobsmith describe`, and 50 per autopilot cycle) or
on demand when the user applies. An overlap on generic job words alone counts as weak
evidence: "Process Engineer" is not half a "Software Engineer". **Autopilot never autofills
a posting whose description hasn't been read**, because the sponsorship disqualifier runs
on the description.

**Parallel, budgeted crawling.** `jobsmith crawl --workers 6` crawls six employers at once.
Each worker holds one employer, so there is one request in flight per tenant. Workers claim
employers with `SELECT … FOR UPDATE SKIP LOCKED`, so a CLI crawl and autopilot never take
the same board. All Workday requests share one token bucket (`ratelimit.WORKDAY`). It starts
at 3 req/s with ±30% jitter, creeps up after successes and halves on a 429. A long
`Retry-After` or a third 429 moves the tenant to the next cycle instead of stalling a
worker. A 429 with `cf-mitigated: challenge` is a Cloudflare bot check: the crawler never
tries to get past one, and holds that tenant off for 24 hours. An earlier version released
and re-claimed failing tenants in a loop, hitting bot-checked hosts 85 times in seconds.
Each employer is now tried once per run. Workday gets an honest user agent
(`jobsmith/0.1`), not a browser string.

**Closed postings drop out, carefully.** A posting counts as open while it appeared in at
least one of its employer's last two complete crawls (`job_is_open`: `last_seen >=
employer.prev_crawled_at`). Crawl stamps are taken at crawl *start*. Three things never
count as a complete crawl: a truncated listing, a `--limit` run, and a crawl that would close
more than 30% of a board's open US postings at once. The last is held and rechecked next
time, since an API hiccup is likelier than a third of a company's jobs vanishing overnight.
Closed rows are kept, because applications point at them, but the feed and autopilot never
show or apply to them.

**Freshness.** Autopilot re-crawls the single-request boards every cycle and Workday in full
once a day. Between full crawls it checks each Workday tenant's newest 2 pages (2–3
requests), which catches new postings without counting as a complete crawl.

For Workday specifically, `jobsmith discover` also exploits a quirk of the API's failure modes:
`422` means the tenant isn't on this shard, `404` means the tenant exists but the site slug is
wrong. So we locate an employer's shard with one cheap probe, then brute-force site slugs
against a tenant already known to be live, instead of searching the whole host × site grid.

Every resolved endpoint is then **identity-checked**. A live job board is not the same thing
as *this employer's* job board: an early version derived the tenant `ms` from "Michigan State
University", and `ms` turned out to be a live Workday tenant belonging to a wealth-management
firm — so Michigan State, Mississippi State and Montana State all silently resolved to a
stranger's postings. Endpoints must prove they belong to the employer before we trust them.

## Coverage: finding where each employer's jobs live

`jobsmith coverage` ranks job platforms by the H-1B filings (LCA count) of the employers on
them, and shows how much of each is crawlable. It decides what to build next. The first
run (Dec 2026) put **19%** of all filings on crawlable boards. Most of the rest sat with
employers whose platform hadn't been checked yet, then on detected Workday tenants that
hadn't been verified, then on platforms with no connector: SuccessFactors (155k filings),
Oracle (96k, connector exists but most configs were unresolved), Phenom (54k), Avature
(42k), iCIMS and Taleo.

**Fingerprinting, fast pass first.** `jobsmith detect` used to load every careers page in
Chromium: about 10 navigations with 2.5 s waits per employer, 3.5 employers a minute,
7 hours for the top 1,500. Most careers pages link straight to their ATS, though, so a
plain-HTTP pass now runs first (16 at a time): fetch the usual careers URLs and
fingerprint where they redirect and every URL in the raw HTML. It settled about 430 of
the first 1,500 employers in 12 minutes. Only the JavaScript shells that reveal nothing
until their scripts run go to the browser. Results are saved as they come, so a
stopped run resumes. A detected Workday link now keeps its shard (`wd5`), so verifying it
costs one probe instead of seven; `jobsmith discover --detected` verifies just those, three
at a time, because nearly every probe of a real tenant lands and twelve at once draws 429s.

**Schema.org JobPosting (`jsonld`).** Employers on their own careers site, or on a
platform with no connector here, usually still publish each posting as JSON-LD, because
that is how a job gets into Google's job search. One connector reads them: the sitemaps
`robots.txt` lists (job-looking URLs first; event pages like "...-career-fair" excluded),
then each posting page's JobPosting, including `responsibilities`/`qualifications`, where
Meta keeps most of the text. `jobsmith jsonld` tries it on the heaviest uncrawlable sponsors
and keeps a site only if a real fetch returns postings whose `hiringOrganization` matches
the employer (or the site is on the employer's own domain). It found Meta, Adobe (a
Phenom site) and MD Anderson. Two traps it now avoids:

- **Test environments in sitemaps.** Bank of America's sitemap lists every posting on
  `careers-sit1`, a test system that serves postings like "rhb-test-nov-20". Sitemap URLs
  must be on the sitemap's own site and never on a `sit`/`uat`/`dev`/`qa`/`staging` host,
  so Bank of America is (correctly) not crawled.
- **A limit counts postings, not pages.** Google's sitemap opens with a Waymo placeholder;
  a one-page budget spent there made `verify` report "no postings".

There is no listing API, so each new posting costs one page read (one a second, more if
`Crawl-delay` asks). Titles are screened from the URL slug first, known postings are
never re-read, and a crawl reads at most 300 pages per site and is marked truncated past
that.

**robots.txt, read correctly.** Python's `urllib.robotparser` takes the first matching rule
(the standard takes the longest), treats `*` and `$` literally, and drops a bare `?` when
it normalizes a rule. Google's `Disallow: /?` (the homepage with a query) became
`Disallow: /`, which blocked the whole site. `jobsmith/robots.py` implements RFC 9309
instead: our own group, else `*`; longest match wins; Allow wins a tie; an absent
robots.txt means no restrictions.

**The big in-house sites.** Each has its own connector, attached through the seed overlay:

- **Amazon** (`amazon`): the JSON behind amazon.jobs search, 100 postings a page with the
  full description, so a crawl is the listing alone. The search stops at 10,000 results
  while the US has ~12,500 postings, so it is split by state. Postings name the hiring
  legal entity (Amazon.com Services, AWS, Amazon Data Services…). There is no entity
  filter, so all of them land on Amazon.com Services LLC, the largest filer, with the
  posting's own entity kept in `extra`.
- **Apple** (`apple`): the US sitemap (~4,500 postings), and each posting page's React
  Router hydration data for the full record.
- **Google** (`google`): robots.txt disallows the paginated search but not job pages, so
  the listing comes from the jobs sitemap and each page's first `AF_initDataCallback`
  block. That block is a positional array, so every field is type-checked and a page that
  doesn't fit is skipped. Postings for other Alphabet companies (Waymo, Verily) are
  dropped: they file their own LCAs.
- **Taleo** (`taleo`): the JSON the career section's own search page posts to, and each
  posting's detail page, where Taleo keeps the description URL-encoded in a hidden
  `initialHistory` field. Many Taleo customers have left (UnitedHealth and MD Anderson to
  their own sites, Iowa and Zions to SelectMinds), so `resolve` accepts a tenant only if
  its default section still serves a Taleo search that returns postings: 8 of the 22
  detected employers (Pitt, UT Southwestern, Temple, WVU, Dallas ISD, HDR, Georgia State,
  SMU). Schneider Electric's section reports 128 postings but lists none; it stays out.
  Taleo sends a malformed gzip body to some clients, so requests ask for `identity`.
- **Microsoft** is not covered. Its careers API answers this client with 429 from the first
  request, and the older API host is gone.

## Status

Working: adding any company (by name, careers URL or list) with automatic job-board
discovery, an optional H-1B sponsor registry (cap-exempt and cap-subject), connectors for Workday,
Greenhouse, Lever, Ashby, SmartRecruiters, Oracle, iCIMS, Cornerstone, Taleo, Amazon, Apple,
Google and schema.org JobPosting sites, board-token
discovery for Greenhouse/Lever/Ashby, endpoint discovery, offline city geocoding for the map,
relevance scoring, eligibility filtering from the user's work-authorization answers, job feed, resume tailoring against a fact
bank, apply queue, and the autofill agent (below) for forms that don't need an account
(Greenhouse, Lever, Ashby and similar single-page forms).

Also working: resume profiles with profile-based matching, onboarding, honest/aggressive
tailoring with diff review, cover letters, the email-driven tracker, autopilot, Workday
account creation (built against a live tenant up to the account page; the steps after it
run only once the user has set up an inbox and password), networking drafts, and level
filters.

Coverage additions: Taleo, Amazon, Apple and Google connectors; a schema.org JobPosting connector for
self-hosted careers sites (Meta, Adobe, MD Anderson so far); `jobsmith coverage` for the ranking.

Not covered: Microsoft (its API refuses this client), PeopleAdmin (`robots.txt` disallows
everything), and SuccessFactors, Phenom and Avature boards that publish no JobPosting data. Many Workday tenants answer this IP with a Cloudflare challenge; the crawler holds
them for 24 hours and never tries to get past one.

Next: a SuccessFactors connector (the largest platform without one, by filings), then
Phenom and Avature.

## Profiles, onboarding and matching

**Resume profiles.** One candidate can have several resumes aimed at different roles ("ML
Engineer", "Data Engineer"). What doesn't change between them, such as contact details,
work authorization, preferences and how to apply, lives once in `data/candidate.yaml`. Each
profile's resume content and target titles live in `data/profiles/<id>.yaml`. A legacy
`profile.yaml` is split into that layout on first run. It is copied, never moved, so the
original stays as a backup.

**Matching comes from the profile** (`match.py`): 0.65 × title similarity to the profile's
target titles, plus 0.35 × coverage of its skills. Titles are normalized first:
"developer" = "engineer", "ML" = "machine learning", and level words are dropped, since
seniority is a filter here, not a match. Every job stores a score per profile, so switching
profile in the feed re-ranks instantly (`jobsmith rescore` recomputes after edits; about 20s
for 10k jobs). While a profile's targets are only *inferred* from past titles, it also keeps
the old hand-written rules' score when that is higher. Without this, a resume whose titles
say "Software Developer" buried the ML and HPC roles the user was actually after. Setting
targets explicitly (onboarding, or the Resume page) makes matching purely profile-based.

**Onboarding** (`/onboarding`) is a first-run flow. Until it's finished, a banner on the Jobs page
links to it; it isn't in the navigation, because every answer it collects stays editable under
Profile and Settings. Resume edits and auto-approve are in Settings → Applying. It walks through: resume, contact, work authorization
(citizenship, sponsorship, basis such as OPT or STEM OPT with OPT stage and EAD date),
preferences (in-person, hybrid or remote, relocation, levels, target roles, locations), how
to apply, and voluntary EEO answers. "How to apply" covers:

- **Resume changes:** *none* (sent as written, no LLM call), *honest* (select and reword
  real facts; the default) or *aggressive* (also drafts bullets for uncovered requirements,
  each marked unverified).
- **Auto-approve edits:** off pauses the agent at `resume_review`. Review then shows a word
  diff of each original fact against its tailored bullet. Bullets can be edited or dropped
  and the PDF is re-rendered before anything is sent.
- **Cover letters:** written from the fact bank, rendered to PDF with the bundled Chromium,
  and attached wherever a form asks. Any sentence carrying a number that no cited fact
  contains is dropped, because a fabricated metric is the worst thing a cover letter can
  hold. The greeting is "Dear Hiring Team": employer names come from legal filings
  ("Mongodb, INC.") and make poor salutations.

## The Profile page

`/profile` has five tabs.

- **Resume.** A live preview of the profile's own resume, plus how it looks: RenderCV template
  (9), font (17), size, left or justified alignment, section order, and **fit to one page**.
  RenderCV has no such option, so a resume that spills over is re-rendered with tighter
  size, spacing and margins, up to 4 steps, and never by dropping content. Every tailored
  resume uses the same style. *Replace* imports a new file; *Original upload* shows that
  file as uploaded. The preview re-renders only when the profile or style changed (a hash
  of both).
- **Cover letter.** On or off, standing instructions, and a letter the user wrote. That
  letter is used for voice only; claims still have to come from the fact bank.
- **Profile details.** Personal info (summary; first, middle and last name, which forms ask
  for separately; a "still missing" list), preferences and target roles, education,
  experience, **projects** (their bullets are facts that tailoring can pick), skills,
  certifications, custom sections, and work authorization.
- **Answers I remember.** Standing instructions scoped to resumes, cover letters or
  applications ("Keep every bullet to two lines"), appended to the matching prompts. The
  fact-bank rules still win on conflict. Also the answer bank learned from reviewed
  forms, with Edit and Forget.
- **Documents.** Photo, transcripts, references, diplomas and certificates, work samples,
  other: at most 12 files and 40 MB, under `data/documents/` (gitignored). Autofill attaches
  the matching kind when an upload field asks ("Unofficial transcript" gets the
  transcript). Filenames that look like identity documents (passport, driver's licence,
  SSN, I-94) are refused, in the browser and on the server.

## Tracker, inbox and autopilot

**The application inbox** is a dedicated address used only for applications, so the app
never reads personal mail. The agent applies under it and `inbox.py` reads it over IMAP
from this machine. Each email is classified in a fixed order: verification, job alert,
rejection, closed, offer, assessment, interview, reminder, recruiter, confirmation. A
rejection usually also says "thank you for applying", and a job alert is full of "apply now"
and "interview", so order matters. The email is then matched to an application by sender
domain, employer name and title, and the **tracker** moves forward. It never moves back: a
late "we received your application" can't undo an interview. Verification codes and links
are handed to the agent while it is signing up somewhere.

**Gmail with Google sign-in** (`gmail.py`) is the default way in; IMAP with an app password
remains for other providers. The user signs in once (OAuth with PKCE and a one-time `state`)
and the app keeps a refresh token in the gitignored settings file. It asks for
`gmail.readonly`, plus `gmail.send` only if the user allows replies, and never modifies the
mailbox. A local app can't ship a shared OAuth client, so the user creates a "Desktop app"
client in their own Google Cloud project once (Settings walks through it; a Desktop client
needs no redirect URI registered). Two gotchas the setup steps call out: an app left in
Google's "Testing" state gets refresh tokens that die after 7 days, so it should be
published (unverified is fine for personal use); and a revoked or expired grant surfaces as
"connect Gmail again" instead of failing silently. Reads use Gmail's history API: the first
sync takes the last 30 days, then each check asks for messages added since the stored
`historyId`, one request when nothing is new, with a fallback to the date window once Gmail
has aged that history out. A Google account may be everyday mail, so with Gmail **only job
mail is stored**. Anything classified "other" that matches no application is dropped. That
includes, say, an Amazon order email, even though amazon.com is an employer here.

**Monitoring.** A watcher thread in the API process checks the inbox every 5 minutes
(configurable, or off), whether or not autopilot is on. A check asks the server only for
UIDs above the last one seen (reset if the mailbox's `UIDVALIDITY` changes), so an idle check
is one small round trip instead of re-downloading 30 days. The mailbox is opened read-only:
read/unread lives in the database, and the app never marks mail read in the user's client.

**The Inbox page** (`/inbox`) lists the mail by category (Interview, Recruiter, Assessment,
Offer, Rejection, Reminder, Applied, Verification, Job alerts, Drafts) with unread counts,
searches subject, sender and body server-side, and filters by receiving address. Each email
shows as a company, not a sender. Princeton's "noreply@princeton.edu" becomes the employer
whose domain sent it; a recruiter writing as jane.doe@roche.com becomes Roche; a platform
sender (Greenhouse, Workday) falls back to the display name. The side panel shows the
watcher's state, the companies applied to, and what needs action: interview invites,
assessments, codes and recruiter mail from the last three weeks, plus applications waiting
on the user. A reply can be drafted from the fact bank (bracketed placeholders for anything
the facts don't hold, such as availability; it never accepts an offer or agrees terms). It is
sent over SMTP only when the user presses Send, never with placeholders left in, and never
to a no-reply address.

**Autopilot** runs inside the API process and wakes every minute; the Settings toggle takes
effect immediately. Each cycle:

1. Checks the inbox for new mail (the watcher also does this on its own schedule).
2. Re-crawls single-request boards (Greenhouse, Lever, Ashby, SmartRecruiters) every cycle
   and paginated ones such as Workday once a day.
3. Autofills the best matches first seen in the last 3 days, above a minimum match and
   within a daily cap, following the submit mode.

Candidates are filtered in SQL, not after the fact. The strongest matches were often all
Workday jobs, and dropping them from an over-fetched page left nothing. It applies to at
most two jobs per employer per cycle.

**Workday accounts** (`workday_apply.py`). With an inbox and a job-site password set up, the
agent goes through Apply → *Apply Manually* and creates (or signs into) the per-employer
account, using `data-automation-id` selectors observed on a live tenant. It confirms the
account from the inbox, then fills each wizard step: My Information, My Experience,
Application Questions, Voluntary Disclosures. In review mode it stops at Review. Two things
it never does: fill Workday's `beecatcher` input (a honeypot that flags bots; the form
reader skips honeypots on every site) or attempt a bot check. Several Workday tenants (WGU,
Intel) sit behind Cloudflare challenges for headless browsers, and those stay "apply on
site". Account creation can conflict with an employer's terms of use; it is opt-in.

**Networking** gives each posting search links for its recruiters, the hiring manager's
team and alumni of the user's school. LinkedIn's terms forbid scraping, and a search in the
user's own logged-in browser finds better people anyway. It also drafts a connection note
(kept under LinkedIn's 300 characters in code), a short message and talking points, all
from the fact bank.

**Pass learns.** Passing on a posting sinks others with similar titles (up to −0.3 by
title-word overlap) and, a little, others from an employer passed on repeatedly.

## The job feed

The Jobs page is a card feed ranked by match, with a side rail showing what's applied, in
progress and up next. Some ranking choices are deliberate:

- **Company filter.** All companies, or (with H-1B data imported) Sponsors H-1B or
  Cap-exempt. It starts on sponsors for someone whose answers say they need sponsorship.
- **US only (on by default).** Postings located abroad are hidden. That covers country names in any case ("Bangalore, INDIA") and Workday's
  ISO-3 prefixes ("IND-Trivandrum"). US markers win: state names and codes ("Austin TX",
  "New Mexico", "Atlanta, Georgia") keep a posting. Bare cities are kept too, because hiding
  a real US job is worse than showing one extra.
- **Employer spreading.** Strong matches tie at 100%, and one company with 40 of them used
  to fill the first screen. Each further posting from the same employer ranks a little
  lower (−0.04), so the first screen is a spread of employers.
- **Tags are real words.** The relevance scorer stores regex patterns; the feed shows what
  each one actually matched in the posting ("PyTorch", "SQL").
- **Pass** hides a posting for good (`jobs.hidden`), so a re-crawl doesn't bring it back.
- **Apply to the top 5** autofills the top five eligible cards one after another in a
  single background task, never five browsers at once. It follows the Settings submit
  mode. Account-gated postings (Workday and the like) link to the employer's site instead
  of offering an autofill that can't work.

**Job details panel.** Clicking a job opens its details beside the feed instead of leaving
jobsmith: location, pay, workplace, level, experience, employment type, the
work-authorization indicators, the company's H-1B record, requirements (experience,
education, field of study) and the full description, with Save, Not interested, Hide
company, View original posting and Apply. The facts are read from the posting by pattern,
so opening a job costs no model call; the panel says so. Descriptions are never rendered
as the job board's HTML: they're turned into plain heading, paragraph and bullet blocks
(`jobdetail.py`), so another site's markup can't run in this app. Entities escaped twice by
some boards are decoded, and boilerplate repeated back to back is collapsed. A posting
jobsmith has only listed shows **Read it now**, which fetches its description on demand.
`/jobs?job=<id>` links straight to a panel.

**An application's page, afterwards.** The header has the company, role, **Find people**
(networking), **Emails (N)** (every email matched to the application) and a status menu.
Tabs: **Timeline**, **Answers**, **Resume** (a preview of the exact resume that was or will
be sent, with Download, and "What I changed" below it; the preview pages are rendered from
the same Typst source as the PDF, so they match it and look the same in every browser,
cached until the resume is re-rendered),
**Cover letter** and **Job description** (as it read when you applied). The page opens on
what needs you: the resume while it waits for approval, the answers while they wait for
review, otherwise the timeline. The timeline reads like a story ("I started applying.",
"Yale University confirmed they got your application. Open email", "I sent it. See
answers"), built from `applications.events` (status changes with their time, recorded by
the agent, by emails, and by you) plus the matched emails. Older applications, from
before events were recorded, get their start and sent moments rebuilt. Below it are your
notes (saved as you type) and the email you applied with, or the account the agent created
on the employer's Workday site.

**Matching an email to an application needs identity, not overlap.** The first version
scored word overlap, and on a real inbox all 7 of its links were wrong: DigitalOcean
invoices and a Termius trial reminder were filed under PayPal, and a newsletter
mentioning "Queen Mary University" and "822 interviews" became an interview invite from the
University of Rochester. A match now needs the employer's own email domain, a
distinctive word of its name (not "university" or "health") in the sender or subject, or
all its distinctive name words in the body together with the job title. And bulk mail (an
unsubscribe header) that matches no application can't be a status email. `jobsmith
inbox-rematch` re-checks stored emails with the current rules; it fixes links, not
statuses already changed (none had been here).

**Watching an application.** While the agent works, the application's page shows it
working: what it's doing now (tailoring the resume, opening the form, reading it, drafting
answers, filling, submitting, or which Workday step), and each question with its answer as
it goes in, marked ✓ filled, ! needs review or ✕ couldn't fill, with a count of answers
reused from earlier applications. The agent writes this to `applications.progress` as it
goes; the page polls it. **Stop applying** sets a flag the agent checks before every field
and again right before submitting, so a stopped application is never sent (tested in
auto-submit mode against a local form: it stopped at field 10 of 40 and the form received
no submission). A stopped application shows what was filled and offers Start again.

## The autofill agent

`jobsmith autofill <job_id>` (or **Autofill** in the Apply queue) opens the job's real
application form in headless Chromium, fills it, and stops for review. The review page
shows every answer next to a screenshot of the filled form, so you can see exactly what
the employer will receive. Settings → *Applying* chooses between **review before submit**
(the default) and **submit automatically**.

Each field is answered from the most certain source available, in this order:

1. **Profile**: name, email, phone, links, current employer, school. These are
   deterministic, and match only on short labels, so "Do you live in the city you listed?"
   is never answered with a city.
2. **Standing answers** (`application_answers` in the profile): work authorization,
   sponsorship, relocation, start date, EEO. The answer is mapped onto whatever options the
   form offers ("Yes, I will require sponsorship now or in the future").
3. **Answer bank** (`data/answers.local.yaml`, gitignored): every non-contact answer you
   approve at submit time, keyed by question text. The next form that asks the same
   question gets your own words back, with no LLM call. Only near-exact question matches
   count, because "Why this company?" must not reuse an answer written for a different
   employer.
4. **One LLM call** for everything left. It is grounded in the fact bank and written in
   your voice, using your banked answers as style examples. The model returns a
   confidence for each answer and may decline (`needs_user`). It is told never to invent
   facts, figures, salary or attestations. Option answers are validated against the
   form's real options.

The form is read from the DOM in whichever frame holds it, because employer career sites
often embed the ATS form in an iframe. For Greenhouse it is also merged with the job's
public question schema (`boards-api…/jobs/{id}?questions=true`), which has the exact
labels, required flags and dropdown options. Greenhouse's React-select dropdowns only
render their options after a click.

**Auto-submit is opt-in and conservative.** It submits only when no required field is
empty, no answer is flagged, and nothing blocked the run. Anything doubtful falls back to
review. It does not solve CAPTCHAs or create ATS accounts. A sign-in wall (Workday,
Taleo, most Oracle tenants) or a visible CAPTCHA challenge becomes a `needs_user` status:
the answers are kept so you can finish by hand. Submission is only reported as `submitted`
when the ATS shows a confirmation. Auto-submission can also conflict with an ATS's terms of
use, so review mode stays the default.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the
development setup and the rules the code follows (verify a platform's real API before
writing a connector, prove changes on live input, obey robots.txt).

## License

[GNU AGPL-3.0](LICENSE). You can use, change and share it freely. If you run a modified
version as a service for other people, you must offer them its source code.
