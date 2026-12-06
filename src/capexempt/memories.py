"""Things the user asked the agent to remember ("Keep every bullet to two
lines"), each scoped to where it applies: resumes, cover letters, or
application answers. They are standing instructions appended to the matching
prompts, never facts: the fact-bank rules still decide what may be claimed.
"""

from __future__ import annotations

import datetime as dt
import secrets
from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parents[2] / "data" / "memories.local.yaml"
SCOPES = {"resumes": "For my resumes", "cover_letters": "For my cover letters", "applications": "For my applications"}
MAX_CHARS = 500


def load() -> list[dict]:
    return (yaml.safe_load(FILE.read_text()) or []) if FILE.exists() else []


def _save(items: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True))


def add(text: str, scope: str) -> dict:
    text = (text or "").strip()[:MAX_CHARS]
    if not text or scope not in SCOPES:
        raise ValueError("text and a valid scope are required")
    item = {"id": secrets.token_hex(4), "text": text, "scope": scope, "created": dt.date.today().isoformat()}
    _save(load() + [item])
    return item


def update(mid: str, text: str | None = None, scope: str | None = None) -> dict:
    items = load()
    for it in items:
        if it["id"] == mid:
            if text is not None and text.strip():
                it["text"] = text.strip()[:MAX_CHARS]
            if scope in SCOPES:
                it["scope"] = scope
            _save(items)
            return it
    raise KeyError(mid)


def forget(mid: str) -> None:
    _save([it for it in load() if it["id"] != mid])


def instructions(scope: str) -> str:
    """The user's standing instructions for one scope, ready to append to a
    system prompt ("" when there are none)."""
    lines = [f"- {it['text']}" for it in load() if it.get("scope") == scope]
    if not lines:
        return ""
    return ("\n\nThe candidate's standing instructions (follow them unless they conflict with the rules "
            "above, which always win):\n" + "\n".join(lines))
