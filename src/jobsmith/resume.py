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


_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _date(value) -> str | None:
    """Normalize a human date to what RenderCV accepts: YYYY, YYYY-MM, YYYY-MM-DD
    or "present". Résumés — and the LLM import that reads them — say "Dec 2023"
    or "05/2021", which RenderCV rejects and then aborts the *entire* render, so
    one odd date on one entry costs you the whole PDF. Anything unparseable
    returns None and the entry simply loses that date instead."""
    s = str(value or "").strip()
    if not s:
        return None
    if s.lower().rstrip(".") in {"present", "current", "now", "ongoing", "to date"}:
        return "present"
    if re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", s):
        return s
    m = re.fullmatch(r"([A-Za-z]{3,9})\.?,?\s+(\d{4})", s)          # Dec 2023
    if m and m.group(1)[:3].lower() in _MONTHS:
        return f"{m.group(2)}-{_MONTHS[m.group(1)[:3].lower()]:02d}"
    m = re.fullmatch(r"(\d{1,2})\s*[/-]\s*(\d{4})", s)              # 12/2023
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"(\d{4})\s*/\s*(\d{1,2})", s)                 # 2023/12
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.search(r"\b(?:19|20)\d{2}\b", s)                         # last resort: the year
    return m.group(0) if m else None


def _dates(start, end) -> dict:
    """The date keys for one RenderCV entry. A lone end date can't be expressed
    as a range (RenderCV requires start_date for end_date), so it becomes the
    single-date `date` field; a lone start date is left open-ended, which
    RenderCV renders as "present" on its own."""
    s, e = _date(start), _date(end)
    if s and e:
        return {"start_date": s, "end_date": e}
    if s:
        return {"start_date": s}
    if e:
        return {"date": e}
    return {}


def _phone(raw: str | None) -> str | None:
    """Put a phone in the E.164 shape RenderCV's validator demands.

    RenderCV runs the number through libphonenumber and rejects the *whole*
    document if it fails, so `render_pdf` retries with the phone stripped — which
    quietly cost every résumé its phone number, since a résumé writes
    "848-313-5386" and the validator only accepts an explicit country code.
    US/CA 10-digit numbers are the common case; anything else is passed through
    untouched for the existing retry to handle."""
    s = (raw or "").strip()
    digits = re.sub(r"\D", "", s)
    if not digits:
        return None
    if s.startswith("+"):
        return f"+{digits}"
    if len(digits) == 10:
        return f"+1{digits}"
    if len(digits) == 11 and digits.startswith("1"):
        return f"+{digits}"
    return s or None


_DEGREE_ABBR = re.compile(
    r"^(Ph\.?\s?D\.?|B\.?\s?S\.?|M\.?\s?S\.?|B\.?A\.?|M\.?A\.?|M\.?B\.?A\.?|B\.?Tech|M\.?Tech|"
    r"Bachelor(?:'s)?(?:\s+of\s+\w+)?|Master(?:'s)?(?:\s+of\s+\w+)?|Doctor(?:ate)?)\b[.,]?\s*",
    re.I,
)


def _degree_area(deg: str) -> dict:
    """Split a stored degree string into RenderCV's `degree` (short credential)
    and `area` (field of study) so the entry renders once.

    The prior regex assumed a comma delimiter; a plain "MS in Computer and
    Information Sciences" had no comma, so the field-of-study strip removed the
    whole value and RenderCV printed the credential twice ("MS in MS in ...").
    Here we split on the first " in " when present, else peel a leading
    credential token; the whole string falls through to `area` if neither shape
    matches, which still renders exactly once.
    """
    deg = (deg or "").strip()
    if not deg:
        return {}
    low = deg.lower()
    if " in " in low:
        i = low.find(" in ")
        credential, field = deg[:i].strip(), deg[i + 4:].strip()
    else:
        m = _DEGREE_ABBR.match(deg)
        if m:
            credential, field = m.group(1).strip(), deg[m.end():].strip()
        else:
            credential, field = "", deg
    # RenderCV shows `degree` + `area`; give it a field to avoid a lone bold
    # credential, and only set `degree` when a field exists to pair it with.
    return {"area": field or credential, "degree": credential} if field else {"area": credential}


def _social(profile: Profile) -> list[dict]:
    c = profile.contact
    out = []
    for network, key in (("LinkedIn", "linkedin"), ("GitHub", "github")):
        url = c.get(key)
        if url:
            out.append({"network": network, "username": url.rstrip("/").split("/")[-1]})
    return out


THEMES = ["sb2nov", "classic", "harvard", "engineeringresumes", "engineeringclassic", "moderncv", "ink", "opal", "ember"]
FONTS = ["Source Sans 3", "Open Sans", "Lato", "Roboto", "Noto Sans", "Raleway", "Poppins", "Ubuntu", "Mukta",
         "Open Sauce Sans", "EB Garamond", "XCharter", "Libertinus Serif", "Gentium Book Plus",
         "New Computer Modern", "Fontin", "DejaVu Sans Mono"]
SECTIONS = ["summary", "skills", "experience", "projects", "education", "certifications", "custom"]
DEFAULT_STYLE = {"theme": "sb2nov", "font": None, "size": 10.0, "alignment": "left", "fit_one_page": True,
                 "sections": SECTIONS}


def style_of(profile: Profile) -> dict:
    st = {**DEFAULT_STYLE, **((profile.raw.get("meta") or {}).get("resume_style") or {})}
    if st["theme"] not in THEMES:
        st["theme"] = "sb2nov"
    if st.get("font") not in FONTS:
        st["font"] = None
    st["size"] = min(12.0, max(8.0, float(st.get("size") or 10)))
    st["alignment"] = st.get("alignment") if st.get("alignment") in ("left", "justified") else "left"
    order = [x for x in st.get("sections") or [] if x in SECTIONS]
    st["sections"] = order + [x for x in SECTIONS if x not in order]
    return st


def build_rendercv(profile: Profile, selection: dict, style: dict | None = None, squeeze: int = 0) -> dict:
    """Assemble a RenderCV document from the profile + a selection (tailored
    or the base resume), in the profile's chosen style. `squeeze` is the
    fit-to-one-page step: each one tightens size, spacing and margins."""
    from .profile import full_name

    c = profile.contact
    st = style or style_of(profile)

    # Group bullets back under their roles/projects, preserving profile order.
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
                **_dates(role.get("start"), role.get("end")),
                "highlights": highlights,
            }
        )

    projects = []
    for proj in profile.raw.get("projects", []) or []:
        highlights = by_role.get(proj.get("id"), [])
        if not highlights or not proj.get("name"):
            continue
        entry = {"name": proj["name"], **_dates(proj.get("start"), proj.get("end")), "highlights": highlights}
        if proj.get("url"):
            entry["summary"] = proj["url"]
        projects.append(entry)

    education = [
        {
            "institution": e.get("school"),
            **_degree_area(e.get("degree", "")),
            "location": e.get("location"),
            **_dates(e.get("start"), e.get("end")),
            "highlights": [x for x in [e.get("notes"), f"GPA: {e['gpa']}" if e.get("gpa") else None] if x],
        }
        for e in profile.education
    ]

    certs = []
    for cert in profile.raw.get("certifications", []) or []:
        if cert.get("name"):
            extra = ", ".join(x for x in (cert.get("issuer"), cert.get("date")) if x)
            certs.append(f"{cert['name']}" + (f" ({extra})" if extra else ""))

    summary = selection.get("summary") or profile.raw.get("summary") or ""
    built: dict = {
        "summary": [summary] if summary else None,
        "skills": [", ".join(selection["skills_ordered"])] if selection.get("skills_ordered") else None,
        "experience": experience or None,
        "projects": projects or None,
        "education": education or None,
        "certifications": certs or None,
    }
    # Insertion order IS the printed order (RenderCV renders sections in
    # mapping order, and `_render` dumps with sort_keys=False).
    sections: dict = {}
    for key in st["sections"]:
        if key == "custom":
            for cs in profile.raw.get("custom_sections", []) or []:
                items = [i for i in cs.get("items") or [] if i]
                if cs.get("title") and items:
                    sections[cs["title"]] = items
        elif built.get(key):
            sections[key] = built[key]

    size = max(8.0, st["size"] - 0.5 * squeeze)
    design: dict = {
        "theme": st["theme"],
        "typography": {"alignment": st["alignment"], "font_size": {"body": f"{size:g}pt"}},
    }
    if st.get("font"):
        design["typography"]["font_family"] = st["font"]
    if squeeze:
        m = f"{max(0.4, 0.7 - 0.1 * squeeze):.2f}in"
        design["page"] = {"top_margin": m, "bottom_margin": m, "left_margin": m, "right_margin": m}
        design["typography"]["line_spacing"] = f"{max(0.35, 0.6 - 0.05 * squeeze):.2f}em"

    return {
        "cv": {
            "name": full_name(c),
            "headline": selection.get("headline"),
            "location": c.get("location"),
            "email": c.get("email"),
            "phone": _phone(c.get("phone")),
            "website": c.get("website") or None,
            "social_networks": _social(profile),
            "sections": sections,
        },
        "design": design,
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


def _pages(path: Path) -> int:
    from pypdf import PdfReader

    try:
        return len(PdfReader(str(path)).pages)
    except Exception:
        return 1


def render_pdf(profile: Profile, selection: dict, slug: str, email: str | None = None) -> Path:
    """Write the RenderCV YAML and render a PDF in the profile's style.
    With "fit to one page" on, a resume that spills over is re-rendered with
    progressively tighter size, spacing and margins (up to 4 steps); if it
    still doesn't fit, the last attempt stands rather than cutting content."""
    OUT.mkdir(parents=True, exist_ok=True)
    workdir = OUT / slug
    workdir.mkdir(parents=True, exist_ok=True)
    st = style_of(profile)

    for squeeze in range(0, 5 if st["fit_one_page"] else 1):
        doc = build_rendercv(profile, selection, st, squeeze)
        if email:
            doc["cv"]["email"] = email
        res = _render(workdir, doc)
        # RenderCV validates the phone against libphonenumber and rejects the
        # whole document on a bad one; retry once without it.
        if res.returncode != 0 and "phone" in (res.stdout + res.stderr).lower():
            doc["cv"]["phone"] = None
            res = _render(workdir, doc)
        if res.returncode != 0:
            raise RuntimeError(f"rendercv failed:\n{res.stdout[-1500:]}\n{res.stderr[-1500:]}")
        if _pages(workdir / "resume.pdf") <= 1:
            break
    return workdir / "resume.pdf"


def render_base(profile: Profile) -> Path:
    """The profile's own resume (no tailoring) in its chosen style: what the
    Resume tab previews and downloads."""
    from .tailor import base_selection

    sel = base_selection(profile)
    sel["summary"] = profile.raw.get("summary") or ""
    return render_pdf(profile, sel, f"profile-{profile.id}")


def preview_pages(pdf_path: str | Path, ppi: int = 144) -> list[Path]:
    """PNG images of a rendered resume's pages, for an in-app preview that
    looks the same in every browser (a PDF in an <iframe> gets each browser's
    viewer chrome, and some download it instead).

    Rendered from the Typst source RenderCV leaves next to the PDF, so the
    images match the PDF exactly; cached, and redone when the source is newer.
    Returns [] when there's no source (the caller falls back to the PDF)."""
    import typst

    pdf_path = Path(pdf_path)
    src_dir = pdf_path.parent / "rendercv_output"
    typ = next(iter(sorted(src_dir.glob("*.typ"))), None) if src_dir.is_dir() else None
    if typ is None:
        return []
    cache = src_dir / "preview"
    cached = sorted(cache.glob("page-*.png"), key=lambda p: int(p.stem.split("-")[1])) if cache.is_dir() else []
    newest_input = max(typ.stat().st_mtime, pdf_path.stat().st_mtime if pdf_path.exists() else 0)
    if cached and all(p.stat().st_mtime >= newest_input for p in cached):
        return cached
    pages = typst.compile(str(typ), format="png", ppi=ppi, root=str(src_dir))
    pages = pages if isinstance(pages, list) else [pages]
    cache.mkdir(exist_ok=True)
    for old in cache.glob("page-*.png"):
        old.unlink()
    out = []
    for i, png in enumerate(pages, 1):
        path = cache / f"page-{i}.png"
        path.write_bytes(png)
        out.append(path)
    return out
