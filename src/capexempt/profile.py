"""Load the user's profile and flatten it into a fact bank.

The fact bank is the list of every atomic, verifiable claim the user can make —
each with a stable ID. Resume tailoring is constrained to selecting and
rephrasing these; it may never emit a claim without a matching fact ID. That
constraint is what keeps a tailored resume truthful.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parents[2] / "data"
PROFILE = DATA / "profile.yaml"
EXAMPLE = DATA / "profile.example.yaml"


@dataclass
class Fact:
    id: str
    text: str
    tags: list[str] = field(default_factory=list)
    metric: str = ""
    # Where this fact lives, for grouping on the rendered resume.
    role_id: str | None = None
    role_title: str | None = None
    role_org: str | None = None


@dataclass
class Profile:
    raw: dict
    facts: list[Fact]

    @property
    def contact(self) -> dict:
        return self.raw.get("contact", {})

    @property
    def answers(self) -> dict:
        return self.raw.get("application_answers", {})

    @property
    def education(self) -> list[dict]:
        return self.raw.get("education", [])

    @property
    def skills(self) -> dict:
        return self.raw.get("skills", {})

    def fact(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fact_id), None)

    def facts_by_role(self) -> dict[str, list[Fact]]:
        """Facts grouped by their role, preserving experience order."""
        out: dict[str, list[Fact]] = {}
        for f in self.facts:
            out.setdefault(f.role_id or "other", []).append(f)
        return out


def load(path: Path | None = None) -> Profile:
    """Load profile.yaml (falling back to the example) and build the fact bank."""
    p = path or (PROFILE if PROFILE.exists() else EXAMPLE)
    raw = yaml.safe_load(p.read_text())

    facts: list[Fact] = []
    for role in raw.get("experience", []):
        for fdata in role.get("facts", []):
            facts.append(
                Fact(
                    id=fdata["id"],
                    text=fdata["text"],
                    tags=fdata.get("tags", []),
                    metric=fdata.get("metric", ""),
                    role_id=role.get("id"),
                    role_title=role.get("title"),
                    role_org=role.get("org"),
                )
            )
    for fdata in raw.get("other_facts", []):
        facts.append(
            Fact(
                id=fdata["id"],
                text=fdata["text"],
                tags=fdata.get("tags", []),
                metric=fdata.get("metric", ""),
                role_id="other",
                role_title="Other",
                role_org="",
            )
        )
    return Profile(raw=raw, facts=facts)


def using_example() -> bool:
    return not PROFILE.exists()
