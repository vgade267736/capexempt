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
    "DATABASE_URL", "postgresql+psycopg://capex:capex@localhost:5433/capex"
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

    # From the Ellis cap-exempt directory (ellis.com/visa-sponsors/cap-exempt),
    # which is itself derived from DOL LCA disclosure data.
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
    # Set when a posting explicitly rules out sponsorship, so it's never surfaced.
    disqualified: Mapped[str | None] = mapped_column(String(200))

    first_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    application: Mapped["Application | None"] = relationship(back_populates="job")


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), unique=True)
    job: Mapped[Job] = relationship(back_populates="application")

    # queued -> tailored -> filled -> submitted -> rejected / interview / offer
    status: Mapped[str] = mapped_column(String(30), default="queued")
    resume_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    log: Mapped[list] = mapped_column(JSONB, default=list)


_engine = None
Session = sessionmaker()


def init_db(echo: bool = False):
    global _engine
    if _engine is None:
        _engine = create_engine(DATABASE_URL, echo=echo, pool_pre_ping=True)
        with _engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(_engine)
        Session.configure(bind=_engine)
    return _engine


def session():
    init_db()
    return Session()
