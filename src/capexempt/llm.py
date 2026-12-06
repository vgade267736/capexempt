"""Provider-agnostic JSON completion.

Every LLM feature (resume tailoring, bullet drafting, resume import) goes through
`complete_json`, which dispatches to the provider the user selected in Settings —
Claude (Anthropic), GPT (OpenAI), Gemini (Google), or OpenRouter (one key,
many vendors) — using each SDK's JSON output mode. Truthfulness does NOT depend
on which model is picked: the
fact-bank constraint is enforced afterward in `tailor.validate()`, in Python, so
a weaker or non-Anthropic model still can't put fabricated experience on a
resume.

Anthropic uses its native structured-output schema; OpenAI, Gemini and OpenRouter
use their JSON modes with the schema described in the prompt (avoids per-SDK
schema-dialect incompatibilities like dynamic-key objects). Claude stays the
recommended default for the strongest schema adherence.
"""

from __future__ import annotations

import json
import time

from . import redact, settings

# Capacity/queue failures only — never auth or bad-model errors, which would
# fail the same way three times and just triple the user's wait.
_TRANSIENT = (
    "resourceexhausted", "resource_exhausted", "rate limit", "rate_limit", "429",
    "overloaded", "capacity", "temporarily unavailable", "502", "503",
)
_RETRIES = 3
_BACKOFF = 4.0  # seconds, multiplied by the attempt number

# Anthropic models new enough to accept `thinking: adaptive`; others omit it.
_ADAPTIVE = {"claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-5", "claude-fable-5"}

_OPENROUTER_URL = "https://openrouter.ai/api/v1"


def _loads(text: str) -> dict:
    """Parse a JSON object, tolerating markdown code fences some models add and
    trailing content after the object (Gemini occasionally appends extra text or
    a duplicate block, which trips strict json.loads with 'Extra data')."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
        if t.lstrip().startswith("json"):
            t = t.lstrip()[4:]
    t = t.strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        # Decode only the first complete JSON value, ignoring anything after it.
        return json.JSONDecoder().raw_decode(t)[0]


def complete_json(system: str, user: str, schema: dict, max_tokens: int = 4000, thinking: bool = True) -> dict:
    """Run a JSON-returning completion on the configured provider/model.

    `user` carries everything derived from the profile, so it is scrubbed of
    direct identifiers here rather than at each call site — one choke point no
    new feature can forget. `system` is a static prompt and holds no user data.
    """
    user = redact.scrub(user, redact.profile_names())
    provider, model = settings.provider_model()
    key = settings.api_key(provider)
    if not key:
        env = settings.PROVIDERS[provider]["env"]
        raise RuntimeError(
            f"No API key set for {settings.PROVIDERS[provider]['label']}. Add one on "
            f"the Settings page (or set {env})."
        )

    label = settings.PROVIDERS[provider]["label"]
    for attempt in range(_RETRIES):
        try:
            return _dispatch(provider, model, system, user, schema, max_tokens, thinking, key)
        except Exception as exc:
            if attempt < _RETRIES - 1 and _transient(exc):
                time.sleep(_BACKOFF * (attempt + 1))
                continue
            if isinstance(exc, RuntimeError):
                raise
            # Auth failure, bad model id, network — surface as a clean error the
            # API turns into a 503, not an uncaught 500.
            raise RuntimeError(f"{label} ({model}) call failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
    raise RuntimeError(f"{label} ({model}) call failed after {_RETRIES} attempts")


def _dispatch(provider, model, system, user, schema, max_tokens, thinking, key) -> dict:
    if provider == "anthropic":
        return _anthropic(model, system, user, schema, max_tokens, thinking, key)
    if provider == "openai":
        return _openai(model, system, user, schema, key, max_tokens=max_tokens)
    if provider == "google":
        return _google(model, system, user, schema, key)
    if provider == "openrouter":
        return _openai(model, system, user, schema, key, base_url=_OPENROUTER_URL, max_tokens=max_tokens)
    raise RuntimeError(f"Unknown LLM provider: {provider}")


def _transient(exc: Exception) -> bool:
    """Is this a capacity blip worth re-trying rather than reporting?

    OpenRouter's free tiers reject with "ResourceExhausted: Worker local total
    request limit reached (67/32)" inside a second or two while a shared queue
    drains, so a short wait usually clears it. A bad key or an unknown model id
    would fail identically on every attempt, so those are excluded.
    """
    msg = str(exc).lower()
    return any(m in msg for m in _TRANSIENT)


def _schema_instruction(schema: dict) -> str:
    return (
        "\n\nRespond with ONLY a JSON object (no prose, no code fences) matching "
        "this JSON schema:\n" + json.dumps(schema)
    )


def _anthropic(model, system, user, schema, max_tokens, thinking, key) -> dict:
    from anthropic import Anthropic

    kwargs = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "output_config": {"format": {"type": "json_schema", "schema": schema}},
    }
    if thinking and model in _ADAPTIVE:
        kwargs["thinking"] = {"type": "adaptive"}
    resp = Anthropic(api_key=key).messages.create(**kwargs)
    text = next(b.text for b in resp.content if b.type == "text")
    return _loads(text)


def _openai(model, system, user, schema, key, base_url: str | None = None, max_tokens: int = 4000) -> dict:
    """OpenAI chat-completions JSON mode. Also serves OpenRouter, which is
    wire-compatible — only the base URL and key differ.

    `max_tokens` is always sent: without it OpenRouter reserves credit for the
    model's full output window and returns 402 on a modestly funded account."""
    from openai import OpenAI

    client = OpenAI(api_key=key, base_url=base_url) if base_url else OpenAI(api_key=key)
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system + _schema_instruction(schema)},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        max_tokens=max_tokens,
    )
    choice = resp.choices[0] if resp.choices else None
    if choice is None:
        # OpenRouter returns 200 with an `error` body when the upstream vendor
        # rejects the request (no credits, unknown model), so `choices` is empty
        # rather than the SDK raising.
        detail = getattr(resp, "error", None) or (getattr(resp, "model_extra", None) or {}).get("error")
        raise RuntimeError(f"No completion returned: {str(detail)[:200]}")
    return _loads(choice.message.content or "")


def _google(model, system, user, schema, key) -> dict:
    from google import genai
    from google.genai import types

    # Keep the Client in a local: a temporary `genai.Client(...).models...`
    # can be GC-finalized mid-call, closing its httpx client and raising
    # "Cannot send a request, as the client has been closed."
    client = genai.Client(api_key=key)
    resp = client.models.generate_content(
        model=model,
        contents=user,
        config=types.GenerateContentConfig(
            system_instruction=system + _schema_instruction(schema),
            response_mime_type="application/json",
        ),
    )
    return _loads(resp.text)
