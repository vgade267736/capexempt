"""Draft strong, metric-forward resume bullets from a user's rough notes.

Same anti-fabrication posture as tailor.py: the model may only structure and
sharpen what the user actually wrote. It must never invent a number, tool, or
employer that isn't in the notes. If a metric is obviously implied but the user
didn't give one, it leaves `metric` blank and asks for it via `note` instead of
guessing.
"""

from __future__ import annotations

from . import llm

DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "description": "Atomic, truthful resume bullets drafted from the user's notes.",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "One strong, metric-forward bullet. Only claims present in the notes."},
                    "metric": {"type": "string", "description": "The number/outcome called out in `text`, verbatim from the notes. Empty string if none was given."},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "Lowercase skill/tech tags mentioned in the notes."},
                },
                "required": ["text", "metric", "tags"],
                "additionalProperties": False,
            },
        },
        "note": {
            "type": ["string", "null"],
            "description": "If a metric is clearly implied but missing, ask the user for it here. Otherwise null.",
        },
    },
    "required": ["facts", "note"],
    "additionalProperties": False,
}


def draft_facts(notes: str, role: str | dict | None = None) -> dict:
    """Turn rough notes into structured, atomic resume bullets.

    `role` is optional context so the model can phrase things in that role's
    register without inventing anything new. The dashboard passes a plain title
    string; a dict ({"title":..., "org":...}) is also accepted.
    """
    role_ctx = ""
    if isinstance(role, dict):
        title, org = role.get("title", ""), role.get("org", "")
        if title or org:
            role_ctx = f"These notes are for the role: {title} @ {org}.\n\n"
    elif isinstance(role, str) and role.strip():
        role_ctx = f"These notes are for the role: {role.strip()}.\n\n"

    system = (
        "You turn a candidate's rough, informal notes into strong, atomic resume "
        "bullets. Split multi-part accomplishments into separate facts. Pull out "
        "any number/outcome into `metric` and keep it verbatim from the notes — "
        "never invent, round, or estimate a number that wasn't given. Never add a "
        "tool, technology, employer, or scope the notes don't mention. If a bullet "
        "clearly implies a measurable result (e.g. 'made it a lot faster') but the "
        "user didn't give a number, leave `metric` as an empty string and use "
        "`note` to ask them for the specific number — do not guess one."
    )
    user = f"{role_ctx}NOTES:\n{notes}\n\nDraft resume bullets from these notes."

    return llm.complete_json(system, user, DRAFT_SCHEMA, max_tokens=2000, thinking=True)
