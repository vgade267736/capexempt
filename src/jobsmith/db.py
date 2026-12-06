"""SQLAlchemy models, backed by Postgres + pgvector."""

from __future__ import annotations

import datetime as dt
import os

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://jobsmith:jobsmith@localhost:5434/jobsmith"
)

# Dimensions for voyage-3 / text-embedding-3-small style models.
EMBED_DIM = 1024


class Base(DeclarativeBase):
    pass


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class Employer(Base):
    """A candidate cap-exempt employer.

    `exempt_category` is our classification, not USCIS's — USCIS makes the
    determination per-petition, and no authoritative list exists. Confidence and
    evidence are stored alongside so a heuristic guess is never mistaken for a
    settled fact.
    """

    __tablename__ = "employers"

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(120), unique=True)
    name: Mapped[str] = mapped_column(String(300))
    state: Mapped[str | None] = mapped_column(String(2))
    city: Mapped[str | None] = mapped_column(String(120))
    # City-level coordinates for the map, geocoded from (city, state) offline.
    lat: Mapped[float | None] = mapped_column(Float)
    lng: Mapped[float | None] = mapped_column(Float)

    # From DOL LCA disclosure data (`jobsmith import-lca`); `domain` comes from
    # the seed overlay or `jobsmith domains`, since DOL publishes no websites.
    fein: Mapped[str | None] = mapped_column(String(20))
    domain: Mapped[str | None] = mapped_column(String(200), index=True)
    naics: Mapped[str | None] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(20), default="seed")

    # Per 8 CFR 214.2(h)(8)(iii)(F):
    #   higher_ed            - institution of higher education
    #   affiliated_nonprofit - nonprofit related to / affiliated with a university
    #   nonprofit_research   - nonprofit research organization
    #   gov_research         - governmental research organization
    exempt_category: Mapped[str] = mapped_column(String(40))
    exempt_confidence: Mapped[float] = mapped_column(Float, default=0.5)
    exempt_evidence: Mapped[list] = mapped_column(JSONB, default=list)

    # Many FFRDCs and national labs sponsor happily but gate technical roles
    # behind a clearance that requires US citizenship. Worth knowing before you
    # spend an application.
    citizenship_risk: Mapped[bool] = mapped_column(Boolean, default=False)

    # Evidence they actually sponsor, from DOL LCA disclosure data. An employer
    # that is cap-exempt on paper but has never filed an LCA is a dead end;
    # this is the field that separates the two.
    lca_count: Mapped[int | None] = mapped_column(Integer)
    lca_median_wage: Mapped[int | None] = mapped_column(Integer)
    lca_cert_rate: Mapped[float | None] = mapped_column(Float)

    ats: Mapped[str | None] = mapped_column(String(40))
    ats_config: Mapped[dict] = mapped_column(JSONB, default=dict)
    ats_verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    notes: Mapped[str | None] = mapped_column(Text)
    # Progress of a company the user added (finding its job board), shown
    # on the Employers page until it is crawlable.
    setup_note: Mapped[str | None] = mapped_column(String(300))
    # "Hide this company": none of its postings appear in the feed.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # When this employer's board was last crawled, so autopilot can re-crawl
    # fast boards hourly and slow (Workday) ones daily.
    last_crawled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # The complete crawl before that: a posting is closed only once it has
    # been missing from both (one listing glitch must not hide live jobs).
    prev_crawled_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Set while a crawl worker holds this employer, so two crawls (CLI and
    # autopilot) never fetch the same board at once.
    crawl_claimed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Why the last crawl didn't count as complete (truncated, held), if so.
    crawl_note: Mapped[str | None] = mapped_column(Text)
    # Platform fingerprinting: when it last ran (found something or not), and
    # the careers page it ended on, which the JSON-LD connector starts from.
    detected_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    careers_url: Mapped[str | None] = mapped_column(Text)
    jobs: Mapped[list["Job"]] = relationship(back_populates="employer")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("employer_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employer_id: Mapped[int] = mapped_column(ForeignKey("employers.id"))
    employer: Mapped[Employer] = relationship(back_populates="jobs")

    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(400))
    location: Mapped[str | None] = mapped_column(String(300))
    remote: Mapped[bool] = mapped_column(Boolean, default=False)
    url: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    posted_on: Mapped[str | None] = mapped_column(String(80))
    # `posted_on` is free text and differs per ATS ("Posted 4 Days Ago", an ISO
    # date, epoch ms). `posted_at` is that parsed into a real timestamp so the
    # feed can actually be sorted by recency. Approximate for Workday's relative
    # strings (derived from crawl time); exact where the ATS gives a real date.
    posted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    # Lets a re-crawl skip re-processing postings whose content hasn't changed.
    content_hash: Mapped[str | None] = mapped_column(String(64))

    relevance: Mapped[float | None] = mapped_column(Float)
    relevance_reasons: Mapped[list] = mapped_column(JSONB, default=list)
    # Match per resume profile ({profile_id: 0..1}); `relevance` mirrors the
    # default profile's so older queries keep working.
    scores: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Set when a posting explicitly rules out sponsorship, so it's never surfaced.
    disqualified: Mapped[str | None] = mapped_column(String(200))
    # What the posting says about work authorization, as codes for the job
    # card: sponsors, no_sponsorship, citizens_only, us_persons, clearance.
    signals: Mapped[list] = mapped_column(JSONB, default=list)
    # Bookmarked by the user ("Save" on the job panel).
    saved: Mapped[bool] = mapped_column(Boolean, default=False)
    # The user passed on this posting in the feed; kept (not deleted) so a
    # re-crawl doesn't resurface it.
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    # Networking for this posting: contact searches and drafted messages.
    outreach: Mapped[dict] = mapped_column(JSONB, default=dict)

    first_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    application: Mapped["Application | None"] = relationship(back_populates="job")


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    job: Mapped[Job] = relationship(back_populates="application")

    # queued -> tailored -> filling -> filled (awaiting review) | needs_user
    #   -> submitting -> submitted -> rejected / interview / offer
    status: Mapped[str] = mapped_column(String(30), default="queued")
    resume_path: Mapped[str | None] = mapped_column(Text)
    # ATS keyword-coverage score for the tailored resume (0..1) and the
    # posting's keywords it didn't hit — surfaced so the user can patch gaps.
    ats_score: Mapped[float | None] = mapped_column(Float)
    ats_missing: Mapped[list] = mapped_column(JSONB, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    log: Mapped[list] = mapped_column(JSONB, default=list)

    # Autofill state: the form as the agent read and answered it (one dict per
    # field — label, kind, options, value, source, confidence, needs_review),
    # anything that stopped it (sign-in wall, CAPTCHA), and a screenshot of the
    # filled form so review shows exactly what the employer would receive.
    form: Mapped[list] = mapped_column(JSONB, default=list)
    blockers: Mapped[list] = mapped_column(JSONB, default=list)
    # While the agent works: {"phase": ..., "fields": [what it has filled so
    # far], "started_at": ...}, for the live "what I'm filling" view.
    progress: Mapped[dict] = mapped_column(JSONB, default=dict)
    # Set by "Stop applying"; the agent checks it before each field and
    # before submitting, and stops without submitting.
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    # Status changes with their time ({"at", "status", "text"}), for the
    # application's timeline; `log` predates it and has no timestamps.
    events: Mapped[list] = mapped_column(JSONB, default=list)
    # The user's own notes ("who I spoke to").
    notes: Mapped[str | None] = mapped_column(Text)
    screenshot_path: Mapped[str | None] = mapped_column(Text)
    form_url: Mapped[str | None] = mapped_column(Text)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # Which resume profile this application uses (None = the default profile).
    profile_id: Mapped[str | None] = mapped_column(String(80))
    # What tailoring produced (bullets with their source fact, headline,
    # summary), kept so review can show original-vs-tailored and the user can
    # edit before anything is sent; and whether they approved it.
    tailoring: Mapped[dict] = mapped_column(JSONB, default=dict)
    resume_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    cover_letter: Mapped[str | None] = mapped_column(Text)
    cover_letter_path: Mapped[str | None] = mapped_column(Text)
    # "manual" (the user hit Apply) or "autopilot", which counts against the
    # autopilot's daily cap.
    source: Mapped[str] = mapped_column(String(20), default="manual")


class InboxMessage(Base):
    """One email from the dedicated application inbox, processed once."""

    __tablename__ = "inbox_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(300), unique=True)
    uid: Mapped[str | None] = mapped_column(String(40))
    sender: Mapped[str] = mapped_column(String(300), default="")
    subject: Mapped[str] = mapped_column(String(500), default="")
    received_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # see inbox.KINDS
    kind: Mapped[str] = mapped_column(String(20), default="other")
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    code: Mapped[str | None] = mapped_column(String(20))
    link: Mapped[str | None] = mapped_column(Text)
    snippet: Mapped[str] = mapped_column(Text, default="")
    # Full text for the reading view. Capped: a newsletter can be megabytes.
    body: Mapped[str | None] = mapped_column(Text)
    # Which address it was sent to (the inbox may receive plus-aliases).
    to_addr: Mapped[str | None] = mapped_column(String(300))
    # Who it's from, as a company: the matched job's employer, an employer
    # whose domain sent it, or the sender's display name.
    company: Mapped[str | None] = mapped_column(String(300))
    employer_id: Mapped[int | None] = mapped_column(ForeignKey("employers.id", ondelete="SET NULL"))
    # Read state lives here only: the mailbox is opened read-only.
    read_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    # An AI-drafted reply the user can edit and send.
    draft: Mapped[str | None] = mapped_column(Text)
    replied_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


def job_is_open():
    """SQL condition: the posting was listed in at least one of its
    employer's last two complete crawls. Closed postings stay in the table (applications point at
    them) but must not be shown or applied to."""
    from sqlalchemy import or_

    # Open = seen in at least one of the employer's last two complete crawls.
    return or_(Employer.prev_crawled_at.is_(None), Job.last_seen >= Employer.prev_crawled_at)


_engine = None
Session = sessionmaker()


# (table, column, SQL type) for every column added after the first release.
# Add new ones here alongside the model change.
_ADDED_COLUMNS = [
    ("applications", "events", "JSONB DEFAULT '[]'"),
    ("applications", "notes", "TEXT"),
    ("applications", "progress", "JSONB DEFAULT '{}'"),
    ("applications", "stop_requested", "BOOLEAN DEFAULT false"),
    ("jobs", "saved", "BOOLEAN DEFAULT false"),
    ("employers", "hidden", "BOOLEAN DEFAULT false"),
    ("jobs", "signals", "JSONB DEFAULT '[]'"),
    ("employers", "setup_note", "VARCHAR(300)"),
    ("inbox_messages", "body", "TEXT"),
    ("inbox_messages", "to_addr", "VARCHAR(300)"),
    ("inbox_messages", "company", "VARCHAR(300)"),
    ("inbox_messages", "employer_id", "INTEGER REFERENCES employers(id) ON DELETE SET NULL"),
    ("inbox_messages", "read_at", "TIMESTAMP WITH TIME ZONE"),
    ("inbox_messages", "draft", "TEXT"),
    ("inbox_messages", "replied_at", "TIMESTAMP WITH TIME ZONE"),
    ("employers", "lat", "DOUBLE PRECISION"),
    ("employers", "lng", "DOUBLE PRECISION"),
    ("applications", "ats_score", "DOUBLE PRECISION"),
    ("applications", "ats_missing", "JSONB DEFAULT '[]'"),
    ("jobs", "hidden", "BOOLEAN DEFAULT false"),
    ("jobs", "scores", "JSONB DEFAULT '{}'"),
    ("jobs", "outreach", "JSONB DEFAULT '{}'"),
    ("applications", "form", "JSONB DEFAULT '[]'"),
    ("applications", "blockers", "JSONB DEFAULT '[]'"),
    ("applications", "screenshot_path", "TEXT"),
    ("applications", "form_url", "TEXT"),
    ("applications", "submitted_at", "TIMESTAMPTZ"),
    ("applications", "profile_id", "VARCHAR(80)"),
    ("applications", "tailoring", "JSONB DEFAULT '{}'"),
    ("applications", "resume_approved", "BOOLEAN DEFAULT false"),
    ("applications", "cover_letter", "TEXT"),
    ("applications", "cover_letter_path", "TEXT"),
    ("applications", "source", "VARCHAR(20) DEFAULT 'manual'"),
    ("employers", "last_crawled_at", "TIMESTAMPTZ"),
    ("employers", "prev_crawled_at", "TIMESTAMPTZ"),
    ("employers", "crawl_claimed_at", "TIMESTAMPTZ"),
    ("employers", "crawl_note", "TEXT"),
    ("employers", "detected_at", "TIMESTAMPTZ"),
    ("employers", "careers_url", "TEXT"),
]


def _add_missing_columns(engine) -> None:
    with engine.begin() as conn:
        have = {
            (t, c)
            for t, c in conn.execute(
                text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'")
            )
        }
        missing = [(t, c, ty) for t, c, ty in _ADDED_COLUMNS if (t, c) not in have]
        if missing:
            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
            for t, c, ty in missing:
                conn.execute(text(f"ALTER TABLE {t} ADD COLUMN IF NOT EXISTS {c} {ty}"))


def init_db(echo: bool = False):
    global _engine
    if _engine is None:
        _engine = create_engine(DATABASE_URL, echo=echo, pool_pre_ping=True)
        with _engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(_engine)
        # Columns that post-date the original create_all (no migration tool in
        # this project). Even `ADD COLUMN IF NOT EXISTS` takes an exclusive lock,
        # so on every process start it queued behind any open transaction (a
        # crawl mid-fetch) and every request queued behind it, freezing the API.
        # So: look first, alter only what's missing, and give up after
        # lock_timeout instead of hanging.
        _add_missing_columns(_engine)
        Session.configure(bind=_engine)
    return _engine


def session():
    init_db()
    return Session()
