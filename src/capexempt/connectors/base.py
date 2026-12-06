from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from bs4 import BeautifulSoup


@dataclass
class RawJob:
    """Normalized posting, ATS-agnostic."""

    external_id: str
    title: str
    url: str
    location: str | None = None
    description: str | None = None
    posted_on: str | None = None
    remote: bool = False
    extra: dict = field(default_factory=dict)

    @property
    def content_hash(self) -> str:
        blob = f"{self.title}|{self.location}|{self.description or ''}"
        return hashlib.sha256(blob.encode()).hexdigest()


class Postings(list):
    """A connector's result: a list of RawJob plus what the crawl learned
    about its own completeness. `truncated` means the listing hit a server
    cap, so a posting missing from it may still be open, and closed-posting
    detection must not run on this crawl."""

    truncated: bool = False
    note: str = ""


def html_to_text(html: str | None) -> str | None:
    """ATS descriptions are HTML blobs. Flatten to text for scoring and for the
    LLM tailoring prompt, which shouldn't waste tokens on markup."""
    if not html:
        return None
    text = BeautifulSoup(html, "html.parser").get_text("\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


class Connector:
    """One per ATS. `fetch` yields every open posting for an employer."""

    name: str = "base"

    def resolve(self, config: dict, employer: dict) -> dict | None:
        """Turn a partial config (e.g. just a tenant hint, or nothing but the
        employer's domain) into a concrete, fetchable one — discovering hosts
        and site numbers as needed. Returns the enriched config to persist, or
        None if no live endpoint could be found. The default trusts the config
        as-is; platforms that need discovery (Oracle, iCIMS) override this."""
        return config

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
        known: set[str] | None = None,
        describe: Callable[[str], bool] | None = None,
    ) -> list[RawJob]:
        """`prescreen` filters on title before descriptions are fetched, so a
        connector can skip a round-trip per obviously-irrelevant posting.
        `descriptions=False` skips the per-posting description fetch entirely —
        used for a fast, complete listing of a company's openings.
        `known` holds external ids already stored with a description: their
        per-posting fetch is skipped (the RawJob comes back with
        extra["known"] = True and no description), so a re-crawl only pays a
        request for postings it hasn't seen.
        `describe` (title -> bool) says whether a new posting is worth its
        description request now; one that isn't comes back listing-only
        (extra["listing_only"] = True) for a later background pass."""
        raise NotImplementedError
