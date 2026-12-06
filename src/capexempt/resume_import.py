"""Import an existing resume (PDF/DOCX/text) into the profile/fact-bank shape.

This only *extracts* — it never writes data/profile.yaml. The user reviews and
edits the result in the profile editor, then PUTs it to /api/profile to save.
The contact block is the one part the model never sees: it is parsed on this
machine by `redact.contact_from_text`, and the text is scrubbed of identifiers
before the call (see redact.py).
Splitting each bullet into atomic facts with the metric pulled out mirrors the
fact-bank discipline the rest of tailoring depends on (see profile.py).
"""

from __future__ import annotations

import io

from . import llm
from . import profile as profile_mod
from . import redact

# No `contact` here on purpose: the contact block is parsed locally in
# `redact.contact_from_text` and never sent, so asking the model for it would
# only invite it to hallucinate identifiers it can no longer see.
IMPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "education": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "school": {"type": "string"},
                    "degree": {"type": "string"},
                    "location": {"type": "string"},
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "gpa": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["school", "degree", "location", "start", "end", "gpa", "notes"],
                "additionalProperties": False,
            },
        },
        "experience": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "org": {"type": "string"},
                    "location": {"type": "string"},
                    "start": {"type": "string"},
                    "end": {"type": "string"},
                    "facts": {
                        "type": "array",
                        "description": "Each accomplishment split into its own atomic, verifiable claim.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "text": {"type": "string"},
                                "metric": {"type": "string", "description": "The number/outcome, verbatim from the resume. Empty string if none."},
                                "tags": {"type": "array", "items": {"type": "string"}},
                            },
                            "required": ["text", "metric", "tags"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["title", "org", "location", "start", "end", "facts"],
                "additionalProperties": False,
            },
        },
        "skills": {
            "type": "object",
            "description": "Skills grouped under short category names (e.g. languages, ml, cloud) as they appear on the resume.",
            "additionalProperties": {"type": "array", "items": {"type": "string"}},
        },
        "other_facts": {
            "type": "array",
            "description": "Accomplishments not tied to a specific role (open source, awards, publications).",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "metric": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["text", "metric", "tags"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["education", "experience", "skills", "other_facts"],
    "additionalProperties": False,
}

# The GET /api/profile shape includes application_answers, but a resume never
# states work-authorization/EEO answers — start them blank so the editor's
# form has somewhere to write, without fabricating a stance for the user.
_BLANK_ANSWERS = {
    "work_authorized_us": False,
    "requires_sponsorship": True,
    "sponsorship_note": "",
    "willing_to_relocate": False,
    "earliest_start_date": "",
    "gender": "Decline to self-identify",
    "race_ethnicity": "Decline to self-identify",
    "veteran_status": "I am not a protected veteran",
    "disability_status": "I do not wish to answer",
}


def extract_text(filename: str, raw: bytes) -> str:
    """Pull plain text out of a PDF or DOCX upload."""
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if name.endswith(".docx"):
        from docx import Document

        doc = Document(io.BytesIO(raw))
        return "\n".join(p.text for p in doc.paragraphs)
    return raw.decode("utf-8", errors="replace")


def import_resume(text: str) -> dict:
    """Extract resume text into the profile/fact-bank shape. Does not save."""
    system = (
        "You extract a resume's content into a structured fact bank. Split each "
        "accomplishment into its own atomic, truthful fact; pull any number/outcome "
        "out into `metric` verbatim (empty string if the resume gives none) and "
        "leave the number out of `metric` only if it's truly absent — never invent "
        "or estimate one. Preserve the resume's own wording; do not add employers, "
        "tools, or claims the resume doesn't contain. Group freestanding skills "
        "(not tied to one bullet) under short category names."
    )
    # Read the contact block here, on this machine, then scrub the text with the
    # name we just found. The choke point in llm.py redacts using the *saved*
    # profile's name, which on a first import is still blank or the example — so
    # the uploaded résumé's own name has to be supplied explicitly.
    contact = redact.contact_from_text(text)
    scrubbed = redact.scrub(text[:20000], [contact.get("name", "")])

    data = llm.complete_json(system, f"RESUME TEXT:\n{scrubbed}", IMPORT_SCHEMA, max_tokens=8000, thinking=True)

    data["contact"] = contact
    data = profile_mod.assign_ids(data)
    data["application_answers"] = dict(_BLANK_ANSWERS)
    data["using_example"] = False
    return data
