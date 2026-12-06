"""Workday applications: per-employer account, then a multi-step wizard.

Workday is most of the feed and puts every application behind an account on
that employer's tenant. The flow, as observed on a live tenant (Dec 2026):

  job page --Apply--> modal (Autofill with Resume | Apply Manually)
  --Apply Manually--> "Create Account/Sign In" (step 1 of 6)
  --> My Information --> My Experience --> Application Questions
  --> Voluntary Disclosures --> Review (--> Submit)

Everything is addressed through Workday's stable `data-automation-id`
attributes. Accounts are created with the user's dedicated application inbox
and the one ATS password they set; a verification email, when a tenant sends
one, is read from that inbox. Created accounts are remembered per tenant so
later applications sign in instead.

Hard lines, same as the generic agent: no CAPTCHA or bot-check solving, never
touch the `beecatcher` honeypot input, and stop (needs_user, with the page's
own error text and a screenshot) on anything unexpected rather than guess.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from urllib.parse import urlparse

import yaml

from . import settings as settings_mod

ACCOUNTS = Path(__file__).resolve().parents[2] / "data" / "ats_accounts.local.yaml"
MAX_STEPS = 9
STEP_WAIT_MS = 4000


def W(aid: str) -> str:
    return f'[data-automation-id="{aid}"]'


def tenant_key(url: str) -> str:
    # salesforce.wd12.myworkdayjobs.com -> salesforce.wd12
    host = urlparse(url).netloc.lower()
    return ".".join(host.split(".")[:2])


def _accounts() -> dict:
    return (yaml.safe_load(ACCOUNTS.read_text()) or {}) if ACCOUNTS.exists() else {}


def _remember(key: str, email: str, verified: bool) -> None:
    acc = _accounts()
    acc[key] = {"email": email, "verified": verified, "created_at": dt.date.today().isoformat()}
    ACCOUNTS.parent.mkdir(parents=True, exist_ok=True)
    ACCOUNTS.write_text(yaml.safe_dump(acc, sort_keys=False))


def _visible(page, aid: str) -> bool:
    try:
        return page.locator(W(aid)).first.is_visible()
    except Exception:
        return False


def _click(page, aid: str, timeout: int = 8000) -> None:
    """Workday overlays some buttons with a sibling `click_filter` div that
    intercepts the click; fall back to it, then to a forced click."""
    btn = page.locator(W(aid)).first
    try:
        btn.click(timeout=timeout)
        return
    except Exception:
        pass
    overlay = btn.locator("xpath=..").locator(W("click_filter"))
    if overlay.count():
        overlay.first.click(timeout=timeout)
    else:
        btn.click(timeout=timeout, force=True)


def _text(loc) -> str:
    try:
        return (loc.inner_text(timeout=1000) or "").strip()
    except Exception:
        return ""


def _errors(page) -> list[str]:
    out = []
    for loc in page.locator(f'{W("errorMessage")}, {W("inputAlert")}, [role="alert"]').all()[:10]:
        t = _text(loc)
        if t and t not in out:
            out.append(t[:200])
    return out


def _bot_check(page) -> bool:
    return "just a moment" in (page.title() or "").lower() or any(
        re.search(r"challenges\.cloudflare|captcha", f.url or "", re.I) for f in page.frames
    )


def _active_step(page) -> str:
    t = _text(page.locator(W("progressBarActiveStep")).first)
    # "current step 3 of 6 My Experience" -> "My Experience"
    m = re.search(r"step \d+ of \d+\s*(.*)", t, re.I | re.S)
    return (m.group(1) if m else t).strip()


def open_apply(page, url: str) -> str | None:
    """Job page -> Apply -> Apply Manually. Returns a blocker message or None."""
    page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    page.wait_for_timeout(STEP_WAIT_MS + 2000)
    if _bot_check(page):
        return "This Workday site shows a bot check (Cloudflare), which the agent doesn't get past. Apply on the site."
    if _visible(page, "legalNoticeAcceptButton"):
        _click(page, "legalNoticeAcceptButton")
    if not page.locator(W("adventureButton")).count():
        return "No Apply button on the posting: it may be closed or need sign-in to view."
    page.locator(W("adventureButton")).first.click()
    page.wait_for_timeout(2500)
    if page.locator(W("applyManually")).count():
        page.locator(W("applyManually")).first.click()
        page.wait_for_timeout(STEP_WAIT_MS)
    return None


def authenticate(page, url: str, job: dict) -> str | None:
    """Sign in, or create the account (and verify it from the inbox). Returns
    a blocker message or None once past step 1."""
    from . import inbox

    email = settings_mod.application_email()
    password = settings_mod.load().get("ats_password")
    if not (email and password):
        return "Set up the application inbox and a job-site password (Settings) so the agent can create Workday accounts."
    key = tenant_key(url)
    known = key in _accounts()

    def sign_in() -> str | None:
        if _visible(page, "signInLink"):
            _click(page, "signInLink")
            page.wait_for_timeout(2000)
        if not _visible(page, "email"):
            return None  # already past sign-in
        page.locator(W("email")).first.fill(email)
        page.locator(W("password")).first.fill(password)
        _click(page, "signInSubmitButton")
        page.wait_for_timeout(STEP_WAIT_MS)
        errs = _errors(page)
        if _visible(page, "password") and errs:
            return "Workday sign-in failed: " + "; ".join(errs[:2])
        return None

    if not _visible(page, "email"):
        return None  # a session already exists
    if known or not _visible(page, "createAccountCheckbox"):
        return sign_in()

    started = dt.datetime.now(dt.timezone.utc)
    page.locator(W("email")).first.fill(email)
    page.locator(W("password")).first.fill(password)
    page.locator(W("verifyPassword")).first.fill(password)
    box = page.locator(W("createAccountCheckbox")).first
    if not box.is_checked():
        box.check(force=True)
    _click(page, "createAccountSubmitButton")
    page.wait_for_timeout(STEP_WAIT_MS + 1000)
    errs = _errors(page)
    body = _text(page.locator("body"))
    if errs and any(re.search(r"already|exists|in use", e, re.I) for e in errs):
        _remember(key, email, verified=True)
        return sign_in()
    if errs and _visible(page, "createAccountSubmitButton"):
        return "Workday didn't accept the new account: " + "; ".join(errs[:2])
    if re.search(r"verify|verification|confirm your (email|account)", body, re.I) and _visible(page, "email") is False:
        hit = inbox.wait_for_code(started, hint=job.get("company"), timeout=240)
        if not hit or not hit.get("link"):
            _remember(key, email, verified=False)
            return "Workday sent a verification email that didn't arrive in time. Open it in the application inbox, then retry."
        page.goto(hit["link"], wait_until="domcontentloaded")
        page.wait_for_timeout(STEP_WAIT_MS)
        _remember(key, email, verified=True)
        blocker = open_apply(page, url)
        return blocker or sign_in()
    _remember(key, email, verified=True)
    return None


def next_step(page) -> list[str]:
    """Save and continue. Returns the page's validation errors, if any."""
    _click(page, "bottom-navigation-next-button")
    page.wait_for_timeout(STEP_WAIT_MS)
    return _errors(page)


def submit(page) -> tuple[str, str]:
    btn = page.locator(W("bottom-navigation-next-button")).first
    if "submit" not in _text(btn).lower():
        return "needs_user", "Reached Review but found no Submit button."
    _click(page, "bottom-navigation-next-button")
    page.wait_for_timeout(STEP_WAIT_MS + 2000)
    body = _text(page.locator("body"))
    if re.search(r"application (has been |was )?submitted|thank you for applying|congratulations", body, re.I):
        return "submitted", "Workday confirmed the submission."
    errs = _errors(page)
    if errs:
        return "error", "Workday rejected the submission: " + "; ".join(errs[:2])
    return "needs_user", "Submitted, but no confirmation was detected. Check the inbox or the Workday candidate home."
