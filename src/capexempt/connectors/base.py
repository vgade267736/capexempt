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

    def fetch(
        self,
        config: dict,
        limit: int | None = None,
        prescreen: Callable[[str], bool] | None = None,
        descriptions: bool = True,
    ) -> list[RawJob]:
        """`prescreen` filters on title before descriptions are fetched, so a
        connector can skip a round-trip per obviously-irrelevant posting.
        `descriptions=False` skips the per-posting description fetch entirely —
        used for a fast, complete listing of a company's openings."""
        raise NotImplementedError
