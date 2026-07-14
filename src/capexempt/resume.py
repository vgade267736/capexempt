"""Render a tailored selection to an ATS-friendly PDF via RenderCV.

We build a RenderCV input file from the profile (contact, education) plus the
tailored bullets (grouped back into their real roles, in the profile's role
order) and shell out to `rendercv render`. RenderCV owns the typography and
produces output that parses cleanly in Workday/Greenhouse/etc.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import yaml

from .profile import Profile

OUT = Path(__file__).resolve().parents[2] / "out"


def _social(profile: Profile) -> list[dict]:
    c = profile.contact
    out = []
    for network, key in (("LinkedIn", "linkedin"), ("GitHub", "github")):
        url = c.get(key)
        if url:
            out.append({"network": network, "username": url.rstrip("/").split("/")[-1]})
    return out


def build_rendercv(profile: Profile, selection: dict) -> dict:
    """Assemble a RenderCV `cv` document from the profile + tailored selection."""
    c = profile.contact

    # Group tailored bullets back under their roles, preserving experience order.
    by_role: dict[str, list[str]] = {}
    for b in selection["bullets"]:
        by_role.setdefault(b["role_id"], []).append(b["rephrased"])

    experience = []
    for role in profile.raw.get("experience", []):
        highlights = by_role.get(role.get("id"), [])
        if not highlights:
            continue  # a role with no relevant facts is left off this version
        experience.append(
            {
                "company": role.get("org"),
                "position": role.get("title"),
                "location": role.get("location"),
                "start_date": role.get("start"),
                "end_date": role.get("end"),
                "highlights": highlights,
            }
        )

    education = [
        {
            "institution": e.get("school"),
            "area": re.sub(r"^(B\.?S\.?|M\.?S\.?|Ph\.?D\.?)[^,]*,?\s*(in\s+)?", "", e.get("degree", ""), flags=re.I) or e.get("degree"),
            "degree": (e.get("degree", "").split(" in ")[0] or "").strip(),
            "location": e.get("location"),
            "start_date": e.get("start"),
            "end_date": e.get("end"),
            "highlights": [x for x in [e.get("notes"), f"GPA: {e['gpa']}" if e.get("gpa") else None] if x],
        }
        for e in profile.education
    ]

    sections: dict = {}
    if selection.get("summary"):
        sections["summary"] = [selection["summary"]]
    if experience:
        sections["experience"] = experience
    if education:
        sections["education"] = education
    if selection.get("skills_ordered"):
        sections["skills"] = [", ".join(selection["skills_ordered"])]

    return {
        "cv": {
            "name": c.get("name"),
            "headline": selection.get("headline"),
            "location": c.get("location"),
            "email": c.get("email"),
            "phone": c.get("phone"),
            "website": c.get("website") or None,
            "social_networks": _social(profile),
            "sections": sections,
        },
        "design": {"theme": "sb2nov"},  # a clean, single-column, ATS-parseable theme
    }


def _render(workdir: Path, doc: dict) -> subprocess.CompletedProcess:
    yaml_path = workdir / "resume.yaml"
    yaml_path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
    # Paths are resolved relative to the input file, so run from workdir and use
    # bare names; --nopng/--nohtml/--nomd keep it to just the PDF.
    return subprocess.run(
        ["rendercv", "render", "resume.yaml",
         "--output-folder", "rendercv_output", "--pdf-path", "resume.pdf",
         "-nopng", "-nohtml", "-nomd"],
        capture_output=True, text=True, cwd=str(workdir),
    )


def render_pdf(profile: Profile, selection: dict, slug: str) -> Path:
    """Write the RenderCV YAML and render a PDF. Returns the PDF path."""
    OUT.mkdir(parents=True, exist_ok=True)
    workdir = OUT / slug
    workdir.mkdir(parents=True, exist_ok=True)

    doc = build_rendercv(profile, selection)
    res = _render(workdir, doc)

    # RenderCV validates the phone against libphonenumber and rejects the whole
    # document on a bad one. A malformed phone shouldn't cost the user a resume —
    # retry once without it.
    if res.returncode != 0 and "phone" in (res.stdout + res.stderr).lower():
        doc["cv"]["phone"] = None
        res = _render(workdir, doc)

    if res.returncode != 0:
        raise RuntimeError(f"rendercv failed:\n{res.stdout[-1500:]}\n{res.stderr[-1500:]}")
    return workdir / "resume.pdf"
