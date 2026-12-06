"""User-configurable LLM settings: which provider/model to use and the API keys.

Keys are the user's own (bring-your-own-key), stored server-side in a gitignored
local file so the app can run on the user's spend instead of a shared key. They
are never returned raw over the API — see `masked()` — only whether each
provider has one set.

A key resolves from the settings file first, then the provider's conventional
environment variable, so an env-only setup keeps working with no config.
"""

from __future__ import annotations

import os
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parents[2] / "data"
SETTINGS = DATA / "settings.local.yaml"

# provider id -> (human label, env var, curated model options; first is default)
PROVIDERS: dict[str, dict] = {
    "anthropic": {
        "label": "Claude (Anthropic)",
        "env": "ANTHROPIC_API_KEY",
        "models": ["claude-opus-4-8", "claude-sonnet-5", "claude-haiku-4-5"],
    },
    "openai": {
        "label": "GPT (OpenAI)",
        "env": "OPENAI_API_KEY",
        "models": ["gpt-5", "gpt-5-mini", "gpt-4.1", "gpt-4o"],
    },
    "google": {
        "label": "Gemini (Google)",
        "env": "GEMINI_API_KEY",
        # Explicit ids, checked against models.list(): the `-latest` aliases
        # this list used to carry stopped resolving (404) for new keys.
        # gemini-3.8-flash leads because it was the best free-tier model in a
        # Dec 2026 comparison: perfect on autofill answers and the only free
        # model that also tailored resumes reliably (~20s). Flash-Lite is
        # fast but skipped free-text answers.
        "models": ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash"],
    },
    "openrouter": {
        "label": "OpenRouter",
        "env": "OPENROUTER_API_KEY",
        # One key, many vendors. Ids are `vendor/model`, spelled exactly as
        # OpenRouter lists them (GET /api/v1/models), and every one here
        # advertises `response_format`, which the JSON path needs. Each was
        # verified with a live call (Dec 2026); the list goes stale within
        # months, so re-check against the catalogue when a call 404s.
        # particle-1:free leads as the best free option: it passed both the
        # autofill and tailoring evals. Other free models tested then either
        # rate-limited constantly (gemma-4) or broke JSON on longer outputs
        # (ernie-5.5-flash-preview, nemotron-3.5-super).
        "models": [
            "particle-ai/particle-1:free",
            "anthropic/claude-sonnet-5.5",
            "anthropic/claude-opus-5.5",
            "anthropic/claude-fable-5.2",
            "anthropic/claude-haiku-5.5",
            "openai/gpt-6.2-sol",
            "google/gemini-4-hydrogen",
            "deepseek/deepseek-v4.1-flash",
            "x-ai/grok-4.7",
            "qwen/qwen4-max",
        ],
    },
}

DEFAULT_PROVIDER = "anthropic"

# How far the autofill agent goes on its own. `review` (default) fills the form
# and waits for the user; `auto` submits when nothing is blocked, missing or
# low-confidence, and still falls back to review otherwise.
SUBMIT_MODES = ("review", "auto")


def load() -> dict:
    raw = {}
    if SETTINGS.exists():
        raw = yaml.safe_load(SETTINGS.read_text()) or {}
    provider = raw.get("provider") or DEFAULT_PROVIDER
    if provider not in PROVIDERS:
        provider = DEFAULT_PROVIDER
    model = raw.get("model") or PROVIDERS[provider]["models"][0]
    keys = raw.get("keys") or {}
    submit_mode = raw.get("submit_mode") if raw.get("submit_mode") in SUBMIT_MODES else "review"
    return {
        "provider": provider, "model": model, "keys": keys, "submit_mode": submit_mode,
        "inbox": raw.get("inbox") or {}, "ats_password": raw.get("ats_password") or "",
        "autopilot": raw.get("autopilot") or {},
        "google": raw.get("google") or {},
    }


def save_google(patch: dict) -> dict:
    """Merge into the Google connection (OAuth client, tokens, account). Kept
    apart from `save()`, which only takes what the Settings form sends: tokens
    come from the OAuth callback and refreshes, never from the browser."""
    raw = (yaml.safe_load(SETTINGS.read_text()) or {}) if SETTINGS.exists() else {}
    google = {**(raw.get("google") or {}), **patch}
    raw["google"] = {k: v for k, v in google.items() if v is not None}
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(yaml.safe_dump(raw, sort_keys=False))
    return raw["google"]


def save(body: dict) -> dict:
    """Persist provider/model and any newly-supplied keys. An omitted or empty
    key leaves the stored one untouched (so re-saving doesn't wipe secrets)."""
    cur = load()
    provider = body.get("provider") or cur["provider"]
    if provider not in PROVIDERS:
        provider = DEFAULT_PROVIDER
    # An omitted model keeps the current one (a partial update such as just
    # the submit mode must not reset it); a provider switch falls back to
    # that provider's default.
    model = (body.get("model") or "").strip() or (
        cur["model"] if provider == cur["provider"] else PROVIDERS[provider]["models"][0]
    )

    keys = dict(cur.get("keys") or {})
    for p, val in (body.get("keys") or {}).items():
        if p in PROVIDERS and isinstance(val, str) and val.strip():
            keys[p] = val.strip()

    submit_mode = body.get("submit_mode")
    if submit_mode not in SUBMIT_MODES:
        submit_mode = cur["submit_mode"]

    # The dedicated application inbox and the ATS account password are secrets
    # like the API keys: an empty value keeps the stored one.
    inbox = dict(cur.get("inbox") or {})
    for k in ("address", "imap_host", "smtp_host", "password"):
        v = (body.get("inbox") or {}).get(k)
        if isinstance(v, str) and (v.strip() or k != "password"):
            inbox[k] = v.strip()
    new_inbox = body.get("inbox") or {}
    if isinstance(new_inbox.get("watch"), bool):
        inbox["watch"] = new_inbox["watch"]
    if isinstance(new_inbox.get("poll_minutes"), int) and 1 <= new_inbox["poll_minutes"] <= 1440:
        inbox["poll_minutes"] = new_inbox["poll_minutes"]
    ats_password = cur.get("ats_password") or ""
    if isinstance(body.get("ats_password"), str) and body["ats_password"]:
        ats_password = body["ats_password"]
    autopilot = {**(cur.get("autopilot") or {}), **(body.get("autopilot") or {})}

    # From the form, only the OAuth client (one-time setup) and the reply
    # permission; tokens are written by the OAuth flow itself.
    google = dict(cur.get("google") or {})
    for k in ("client_id", "client_secret"):
        v = (body.get("google") or {}).get(k)
        if isinstance(v, str) and v.strip():
            google[k] = v.strip()
    if isinstance((body.get("google") or {}).get("allow_send"), bool):
        google["allow_send"] = body["google"]["allow_send"]

    data = {"provider": provider, "model": model, "keys": keys, "submit_mode": submit_mode,
            "inbox": inbox, "ats_password": ats_password, "autopilot": autopilot, "google": google}
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(yaml.safe_dump(data, sort_keys=False))
    return data


def provider_model() -> tuple[str, str]:
    s = load()
    return s["provider"], s["model"]


def api_key(provider: str) -> str | None:
    """The key for a provider: settings file first, then its env var."""
    s = load()
    return (s.get("keys") or {}).get(provider) or os.getenv(PROVIDERS[provider]["env"])


def masked() -> dict:
    """Safe-to-return settings for the UI: selected provider/model, the model
    catalog, and which providers have a key — never the keys themselves."""
    s = load()
    return {
        "provider": s["provider"],
        "model": s["model"],
        "submit_mode": s["submit_mode"],
        "inbox": {
            "address": (s.get("inbox") or {}).get("address", ""),
            "imap_host": (s.get("inbox") or {}).get("imap_host", "") or "imap.gmail.com",
            "has_password": bool((s.get("inbox") or {}).get("password")),
            "smtp_host": (s.get("inbox") or {}).get("smtp_host", ""),
            "watch": (s.get("inbox") or {}).get("watch", True) is not False,
            "poll_minutes": int((s.get("inbox") or {}).get("poll_minutes") or 5),
        },
        "google": {
            "has_client": bool((s.get("google") or {}).get("client_id") and (s.get("google") or {}).get("client_secret")),
            "client_id": (s.get("google") or {}).get("client_id", ""),
            "connected": bool((s.get("google") or {}).get("refresh_token")),
            "email": (s.get("google") or {}).get("email"),
            "can_send": "https://www.googleapis.com/auth/gmail.send" in ((s.get("google") or {}).get("scopes") or ""),
            "allow_send": bool((s.get("google") or {}).get("allow_send")),
        },
        "has_ats_password": bool(s.get("ats_password")),
        "autopilot": autopilot_settings(),
        "providers": [
            {
                "id": pid,
                "label": meta["label"],
                "models": meta["models"],
                "env": meta["env"],
                "has_key": bool(api_key(pid)),
            }
            for pid, meta in PROVIDERS.items()
        ],
    }


def application_email() -> str | None:
    """The address applications go out under: the dedicated inbox when one is
    set up, so ATS mail lands where the app can read it, not in personal mail."""
    s = load()
    google = s.get("google") or {}
    if google.get("refresh_token") and google.get("email"):
        return google["email"]
    return (s.get("inbox") or {}).get("address") or None


AUTOPILOT_DEFAULTS = {"enabled": False, "daily_cap": 20, "min_match": 0.7, "interval_minutes": 60, "profile": None}


def autopilot_settings() -> dict:
    return {**AUTOPILOT_DEFAULTS, **(load().get("autopilot") or {})}
