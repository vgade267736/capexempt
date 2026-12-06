"""Load the user's profile and flatten it into a fact bank.

The fact bank is the list of every atomic, verifiable claim the user can make —
each with a stable ID. Resume tailoring is constrained to selecting and
rephrasing these; it may never emit a claim without a matching fact ID. That
constraint is what keeps a tailored resume truthful.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parents[2] / "data"
PROFILE = DATA / "profile.yaml"  # legacy single profile; migrated, then only a backup
EXAMPLE = DATA / "profile.example.yaml"
# Multiple resume profiles (one per target role: "ML Engineer", "Data Scientist")
# share one candidate: contact details, work authorization, preferences and how
# to apply. So those live once in candidate.yaml and each profile file holds
# only its own resume content and targets.
CANDIDATE = DATA / "candidate.yaml"
PROFILES_DIR = DATA / "profiles"
SHARED_KEYS = ["contact", "application_answers", "preferences", "apply_style", "cover_letter_prefs"]

# Key order matches profile.example.yaml, so a saved profile.yaml reads the same
# way the annotated example does.
_TOP_LEVEL_ORDER = ["contact", "application_answers", "summary", "education", "experience", "projects",
                    "skills", "certifications", "custom_sections", "other_facts"]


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
    def id(self) -> str:
        return (self.raw.get("meta") or {}).get("id", "default")

    @property
    def name(self) -> str:
        return (self.raw.get("meta") or {}).get("name", "Default")

    @property
    def targets(self) -> list[str]:
        """Job titles this profile is aimed at. Falls back to the titles the
        candidate has actually held, which is what "inferred from your resume"
        means when nothing was set explicitly."""
        explicit = [t for t in (self.raw.get("meta") or {}).get("targets") or [] if t]
        if explicit:
            return explicit
        return list(dict.fromkeys(r.get("title") for r in self.raw.get("experience", []) if r.get("title")))

    @property
    def preferences(self) -> dict:
        return self.raw.get("preferences") or {}

    @property
    def apply_style(self) -> dict:
        return self.raw.get("apply_style") or {}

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


def _read(path: Path) -> dict:
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}


def _dump(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def migrate() -> None:
    """One-time split of a legacy profile.yaml into candidate.yaml plus
    profiles/default.yaml. profile.yaml is copied, never moved or deleted, so
    it stays as a backup."""
    if PROFILES_DIR.exists() or not PROFILE.exists():
        return
    raw = _read(PROFILE)
    cand = {k: raw[k] for k in SHARED_KEYS if k in raw}
    cand["default_profile"] = "default"
    body = {k: v for k, v in raw.items() if k not in SHARED_KEYS}
    body["meta"] = {"id": "default", "name": "Default", "targets": []}
    _dump(CANDIDATE, cand)
    _dump(PROFILES_DIR / "default.yaml", body)


def candidate() -> dict:
    migrate()
    return _read(CANDIDATE)


def save_candidate(updates: dict) -> dict:
    cand = candidate()
    for k, v in updates.items():
        if isinstance(v, dict) and isinstance(cand.get(k), dict):
            cand[k] = {**cand[k], **v}
        else:
            cand[k] = v
    _dump(CANDIDATE, cand)
    return cand


def list_profiles() -> list[dict]:
    migrate()
    default = candidate().get("default_profile")
    out = []
    for f in sorted(PROFILES_DIR.glob("*.yaml")) if PROFILES_DIR.exists() else []:
        meta = _read(f).get("meta") or {}
        pid = meta.get("id") or f.stem
        out.append({"id": pid, "name": meta.get("name") or pid, "targets": meta.get("targets") or [],
                    "default": pid == default})
    if out and not any(p["default"] for p in out):
        out[0]["default"] = True
    return out


def default_id() -> str | None:
    ps = list_profiles()
    return next((p["id"] for p in ps if p["default"]), None)


def _profile_path(profile_id: str) -> Path:
    return PROFILES_DIR / f"{slugify(profile_id)}.yaml"


def load(profile_id: str | None = None, path: Path | None = None) -> Profile:
    """Load one resume profile merged with the shared candidate data, and build
    its fact bank. No profile id means the default profile; with nothing saved
    yet, the annotated example."""
    if path is not None:
        raw = yaml.safe_load(path.read_text())
    else:
        migrate()
        pid = profile_id or default_id()
        if pid and _profile_path(pid).exists():
            raw = {**_read(_profile_path(pid)), **candidate()}
            raw.pop("default_profile", None)
            raw.setdefault("meta", {}).setdefault("id", pid)
        else:
            raw = yaml.safe_load(EXAMPLE.read_text())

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
    # Project bullets are facts too, so tailoring can pick them for a posting.
    for proj in raw.get("projects", []) or []:
        for fdata in proj.get("facts", []) or []:
            if not fdata.get("id") or not fdata.get("text"):
                continue
            facts.append(
                Fact(
                    id=fdata["id"],
                    text=fdata["text"],
                    tags=fdata.get("tags", []),
                    metric=fdata.get("metric", ""),
                    role_id=proj.get("id"),
                    role_title=proj.get("name"),
                    role_org="Project",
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
    migrate()
    return not list_profiles()


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "x"


def _next_free(base: str, taken: set[str], *, bare_first: bool) -> str:
    """First of `base` (if bare_first and free), else `base-2`, `base-3`, ..."""
    if bare_first and base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


def assign_ids(data: dict) -> dict:
    """Fill in stable slug ids for any role/fact the editor added without one.

    Roles get `role-<org-slug>` (deduped with a numeric suffix); facts get
    `<org-slug>-<n>` scoped to their role, and other_facts get `other-<n>`.
    Existing ids are left untouched so previously-generated resumes/links that
    reference a fact_id keep resolving to the same fact.
    """
    # Fact ids are looked up in a flat list across all roles (Profile.fact), so
    # they must be unique document-wide, not just within one role.
    seen_fact_ids: set[str] = set()
    for role in data.get("experience", []):
        for fdata in role.get("facts", []):
            if fdata.get("id"):
                seen_fact_ids.add(fdata["id"])
    for fdata in data.get("other_facts", []):
        if fdata.get("id"):
            seen_fact_ids.add(fdata["id"])
    for proj in data.get("projects", []) or []:
        for fdata in proj.get("facts", []) or []:
            if fdata.get("id"):
                seen_fact_ids.add(fdata["id"])

    seen_role_ids = {role["id"] for role in data.get("experience", []) if role.get("id")}
    for role in data.get("experience", []):
        if not role.get("id"):
            rid = _next_free(f"role-{slugify(role.get('org', ''))}", seen_role_ids, bare_first=True)
            role["id"] = rid
            seen_role_ids.add(rid)

        org_slug = slugify(role.get("org", ""))
        for fdata in role.get("facts", []):
            if not fdata.get("id"):
                n = 1
                while f"{org_slug}-{n}" in seen_fact_ids:
                    n += 1
                fid = f"{org_slug}-{n}"
                fdata["id"] = fid
                seen_fact_ids.add(fid)

    taken_proj = {p["id"] for p in data.get("projects", []) or [] if p.get("id")}
    for proj in data.get("projects", []) or []:
        if not proj.get("id"):
            pid = _next_free(f"proj-{slugify(proj.get('name', ''))}", taken_proj, bare_first=True)
            proj["id"] = pid
            taken_proj.add(pid)
        for fdata in proj.get("facts", []) or []:
            if not fdata.get("id"):
                n = 1
                while f"{proj['id']}-{n}" in seen_fact_ids:
                    n += 1
                fdata["id"] = f"{proj['id']}-{n}"
                seen_fact_ids.add(fdata["id"])

    for fdata in data.get("other_facts", []):
        if not fdata.get("id"):
            n = 1
            while f"other-{n}" in seen_fact_ids:
                n += 1
            fid = f"other-{n}"
            fdata["id"] = fid
            seen_fact_ids.add(fid)
    return data


def write(profile_dict: dict, profile_id: str | None = None) -> str:
    """Save an edited profile: shared keys (contact, work authorization,
    preferences, apply style) to candidate.yaml, the rest to the profile's own
    file. Assigns stable ids where missing. Returns the profile id."""
    migrate()
    data = assign_ids(dict(profile_dict))
    data.pop("using_example", None)
    pid = profile_id or (data.get("meta") or {}).get("id") or default_id() or "default"
    shared = {k: data.pop(k) for k in SHARED_KEYS if k in data}
    existing = _read(_profile_path(pid))
    meta = {**(existing.get("meta") or {}), **(data.pop("meta", None) or {}), "id": pid}
    meta.setdefault("name", "Default" if pid == "default" else pid)
    ordered = {k: data[k] for k in _TOP_LEVEL_ORDER if k in data}
    for k, v in data.items():
        if k not in ordered:
            ordered[k] = v
    ordered["meta"] = meta
    _dump(_profile_path(pid), ordered)
    if shared:
        save_candidate(shared)
    if not candidate().get("default_profile"):
        save_candidate({"default_profile": pid})
    return pid


def create_profile(name: str, copy_from: str | None = None, targets: list[str] | None = None) -> str:
    """A new resume profile, usually a copy of an existing one retargeted at a
    different role (the "duplicate" flow)."""
    migrate()
    base = slugify(name)
    taken = {p["id"] for p in list_profiles()}
    pid = _next_free(base, taken, bare_first=True)
    src = load(copy_from).raw if copy_from or default_id() else yaml.safe_load(EXAMPLE.read_text())
    body = {k: v for k, v in src.items() if k not in SHARED_KEYS and k != "meta"}
    body["meta"] = {"id": pid, "name": name.strip() or pid, "targets": [t for t in (targets or []) if t]}
    _dump(_profile_path(pid), body)
    if not candidate().get("default_profile"):
        save_candidate({"default_profile": pid})
    return pid


def update_meta(profile_id: str, name: str | None = None, targets: list[str] | None = None) -> None:
    path = _profile_path(profile_id)
    body = _read(path)
    meta = body.get("meta") or {"id": profile_id}
    if name is not None:
        meta["name"] = name.strip() or meta.get("name")
    if targets is not None:
        meta["targets"] = [t.strip() for t in targets if t and t.strip()]
    body["meta"] = meta
    _dump(path, body)


def delete_profile(profile_id: str) -> None:
    ps = list_profiles()
    if len(ps) <= 1:
        raise ValueError("can't delete the only profile")
    _profile_path(profile_id).unlink(missing_ok=True)
    if candidate().get("default_profile") == profile_id:
        save_candidate({"default_profile": next(p["id"] for p in ps if p["id"] != profile_id)})


def set_default(profile_id: str) -> None:
    if not _profile_path(profile_id).exists():
        raise ValueError(f"no profile {profile_id}")
    save_candidate({"default_profile": profile_id})


def split_name(contact: dict) -> tuple[str, str, str]:
    """(first, middle, last): explicit fields win, else split the full name.
    Forms ask for these separately, and a four-part name like "Ana Maria
    de la Cruz" has no guessable middle, so an explicit first-name field matters."""
    first, middle, last = (contact.get("first_name") or "").strip(), (contact.get("middle_name") or "").strip(), (contact.get("last_name") or "").strip()
    if first or last:
        return first, middle, last
    parts = (contact.get("name") or "").split()
    if not parts:
        return "", "", ""
    return parts[0], " ".join(parts[1:-1]), parts[-1] if len(parts) > 1 else ""


def full_name(contact: dict) -> str:
    first, middle, last = split_name(contact)
    return " ".join(x for x in (first, middle, last) if x) or (contact.get("name") or "")


def update_style(profile_id: str, style: dict) -> None:
    path = _profile_path(profile_id)
    body = _read(path)
    meta = body.get("meta") or {"id": profile_id}
    meta["resume_style"] = style
    body["meta"] = meta
    _dump(path, body)
