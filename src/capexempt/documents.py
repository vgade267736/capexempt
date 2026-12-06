"""Extra documents some applications ask for: photo, transcripts, references,
diplomas and certificates, work and writing samples.

Stored on this machine under data/documents/ (gitignored), indexed in
index.yaml. Autofill attaches one when a form's upload field asks for that kind
of document; anything it can't place stays for the user to choose.

Identity documents are refused outright: employers collect those on their own
forms after an offer, and a stray passport scan is the worst thing an
automated uploader could send.
"""

from __future__ import annotations

import datetime as dt
import re
import secrets
from pathlib import Path

import yaml

DIR = Path(__file__).resolve().parents[2] / "data" / "documents"
INDEX = DIR / "index.yaml"
CATEGORIES = {
    "photo": "Photo",
    "transcripts": "Transcripts",
    "references": "References",
    "certificates": "Diplomas and certificates",
    "samples": "Work and writing samples",
    "other": "Other",
}
MAX_DOCS, MAX_TOTAL, MAX_FILE = 12, 40 * 1024 * 1024, 10 * 1024 * 1024
ALLOWED = {".pdf", ".docx", ".doc", ".png", ".jpg", ".jpeg", ".txt"}
_ID_DOC = re.compile(r"passport|driver'?s?[ _-]?licen|\bssn\b|social[ _-]?security|national[ _-]?id|aadha?r|\bvisa[ _-]?stamp|\bi-?94\b|\bi-?20\b|\bead[ _-]?card", re.I)

# Upload-field label -> category, for autofill.
_FIELD = [
    ("photo", re.compile(r"photo|headshot|picture|portrait", re.I)),
    ("transcripts", re.compile(r"transcript|academic record|grade report|marks? ?sheet|proof of enrol", re.I)),
    ("references", re.compile(r"reference|recommendation|referee", re.I)),
    ("certificates", re.compile(r"certificat|diploma|degree (copy|certificate)|licen[cs]e", re.I)),
    ("samples", re.compile(r"portfolio|writing sample|work sample|sample of (your )?work|code sample", re.I)),
]


def load() -> list[dict]:
    return (yaml.safe_load(INDEX.read_text()) or []) if INDEX.exists() else []


def _save(items: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(yaml.safe_dump(items, sort_keys=False, allow_unicode=True))


def usage() -> dict:
    items = load()
    return {"count": len(items), "bytes": sum(i.get("size", 0) for i in items),
            "max_docs": MAX_DOCS, "max_bytes": MAX_TOTAL, "max_file": MAX_FILE}


def add(filename: str, data: bytes, category: str) -> dict:
    name = Path(filename or "document").name
    ext = Path(name).suffix.lower()
    if category not in CATEGORIES:
        raise ValueError("unknown document category")
    if ext not in ALLOWED:
        raise ValueError(f"{ext or 'that file type'} isn't supported; use PDF, Word, PNG or JPG")
    if _ID_DOC.search(name):
        raise ValueError("That looks like an identity document. Don't upload IDs here; employers ask for those on their own forms.")
    if len(data) > MAX_FILE:
        raise ValueError(f"file is over {MAX_FILE // (1024 * 1024)} MB")
    u = usage()
    if u["count"] >= MAX_DOCS:
        raise ValueError(f"limit of {MAX_DOCS} documents reached; remove one first")
    if u["bytes"] + len(data) > MAX_TOTAL:
        raise ValueError(f"over the {MAX_TOTAL // (1024 * 1024)} MB total; remove a document first")
    did = secrets.token_hex(6)
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / f"{did}{ext}").write_bytes(data)
    item = {"id": did, "category": category, "name": name, "ext": ext, "size": len(data),
            "added": dt.date.today().isoformat()}
    _save(load() + [item])
    return item


def path(did: str) -> Path | None:
    for i in load():
        if i["id"] == did:
            p = DIR / f"{did}{i['ext']}"
            return p if p.exists() else None
    return None


def remove(did: str) -> None:
    p = path(did)
    if p:
        p.unlink(missing_ok=True)
    _save([i for i in load() if i["id"] != did])


def for_field(label: str) -> tuple[str | None, str]:
    """(file path, note) for an upload field, by what it asks for. The most
    recently added document of the matching kind wins; with several, the note
    says which was picked so review can catch a wrong one."""
    for cat, pat in _FIELD:
        if pat.search(label or ""):
            docs = [i for i in load() if i["category"] == cat]
            if not docs:
                return None, f"Asks for {CATEGORIES[cat].lower()}; add one under Profile → Documents."
            pick = sorted(docs, key=lambda i: i.get("added", ""))[-1]
            note = f"Attached {pick['name']}" + (f" (one of {len(docs)} {CATEGORIES[cat].lower()})" if len(docs) > 1 else "")
            return str(DIR / f"{pick['id']}{pick['ext']}"), note
    return None, ""
