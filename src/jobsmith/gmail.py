"""Gmail, connected with Google sign-in (OAuth 2.0) instead of an app password.

The user signs in once; the app keeps a refresh token and reads mail through
the Gmail API. Access is read-only (`gmail.readonly`) unless the user also
allows replies, which adds `gmail.send`. Nothing else is requested, and the
app never modifies the mailbox.

A local app can't ship a shared OAuth client, so the user creates one in their
own Google Cloud project (a "Desktop app" client needs no redirect URI
registered: Google accepts any localhost redirect for it). The sign-in uses
PKCE and a one-time `state`, so the callback only accepts the flow this
process started.

Incremental reads use Gmail's history API: after the first sync (the last 30
days), each check asks for messages added since the stored `historyId`, one
small request when nothing has arrived. If that id has aged out (Gmail keeps
about a week of history), the check falls back to the date window; messages
are stored once by Message-ID, so re-reading is harmless.

Unverified OAuth apps in the "Testing" publishing state get refresh tokens that
expire after 7 days; the Settings page says to publish the app (to production,
still unverified, for personal use) so monitoring doesn't stop every week.
"""

from __future__ import annotations

import base64
import datetime as dt
import email
import hashlib
import re
import secrets
import time
from urllib.parse import urlencode

import httpx

from . import settings as settings_mod

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
DEFAULT_PUBLIC_URL = "http://localhost:3000"
# Mail Gmail itself files away, and the user's own sent mail, are not news.
SKIP_LABELS = {"SENT", "DRAFT", "SPAM", "TRASH", "CHAT"}

# OAuth flows this process started: state -> (code_verifier, scopes, expiry).
_pending: dict[str, tuple[str, str, float]] = {}


class GoogleAuthError(RuntimeError):
    """The stored grant no longer works; the user has to sign in again."""


def _client() -> httpx.Client:
    return httpx.Client(timeout=30)


def cfg() -> dict:
    return settings_mod.load().get("google") or {}


def connected() -> bool:
    return bool(cfg().get("refresh_token"))


def can_send() -> bool:
    return SEND_SCOPE in (cfg().get("scopes") or "")


def redirect_uri() -> str:
    import os

    base = (cfg().get("public_url") or os.environ.get("JOBSMITH_PUBLIC_URL") or DEFAULT_PUBLIC_URL).rstrip("/")
    return f"{base}/api/google/callback"


# ---------------------------------------------------------------- sign-in

def _preflight(url: str, client: httpx.Client | None = None) -> None:
    """Ask Google whether it will accept this sign-in before sending the user.
    Google validates the client and redirect URI before any login and answers
    a bad request by redirecting to its own error page, where the user is
    stuck with "redirect_uri_mismatch" and no way back. Reading that answer
    here turns it into instructions in the app instead."""
    own = client is None
    client = client or httpx.Client(timeout=15)
    try:
        r = client.get(url, follow_redirects=False)
    except httpx.HTTPError:
        return  # can't tell; let the browser try
    finally:
        if own:
            client.close()
    loc = r.headers.get("location", "")
    if "/oauth/error" not in loc and "authError=" not in loc:
        return
    code = ""
    m = re.search(r"authError=([^&]+)", loc)
    if m:
        from urllib.parse import unquote
        raw = unquote(m.group(1))
        try:
            text = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("latin-1")
            hit = re.search(r"(redirect_uri_mismatch|invalid_client|invalid_request|unauthorized_client|access_denied|org_internal|disabled_client|deleted_client)", text)
            code = hit.group(1) if hit else ""
        except ValueError:
            pass
    if code == "redirect_uri_mismatch":
        raise RuntimeError(
            f"Google won't send you back to this app yet. Your OAuth client is a \"Web application\" client, which only "
            f"accepts registered addresses: in Google Cloud Console → Credentials → your client → Authorized redirect URIs, "
            f"add {redirect_uri()} exactly, save, wait a few minutes, then sign in again. (Or create a \"Desktop app\" "
            f"client instead, which needs no redirect URI.)")
    if code in ("invalid_client", "deleted_client"):
        raise RuntimeError("Google doesn't recognize this OAuth client ID. Check it in Settings (Change client), "
                           "or create a new one under Google Cloud Console → Credentials.")
    if code == "disabled_client":
        raise RuntimeError("This OAuth client is disabled in Google Cloud Console. Enable it, or create a new one.")
    if code:
        raise RuntimeError(f"Google refused the sign-in request ({code}). Check the OAuth client in Settings.")


def start_auth(allow_send: bool = False, check: bool = True) -> str:
    """The Google consent URL for a new sign-in, checked with Google first."""
    c = cfg()
    if not (c.get("client_id") and c.get("client_secret")):
        raise RuntimeError("Add your Google OAuth client ID and secret first (Settings → Application inbox).")
    now = time.time()
    for k in [k for k, v in _pending.items() if v[2] < now]:
        _pending.pop(k, None)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    scopes = " ".join(["openid", "email", READ_SCOPE] + ([SEND_SCOPE] if allow_send else []))
    _pending[state] = (verifier, scopes, now + 600)
    url = AUTH_URL + "?" + urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect_uri(), "response_type": "code",
        "scope": scopes, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        # offline + consent: Google only returns a refresh token on a fresh consent.
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true",
    })
    if check:
        try:
            _preflight(url)
        except RuntimeError:
            _pending.pop(state, None)
            raise
    return url


def finish_auth(code: str, state: str, client: httpx.Client | None = None) -> str:
    """Exchange the callback's code for tokens; returns the account's address."""
    pending = _pending.pop(state, None)
    if not pending or pending[2] < time.time():
        raise RuntimeError("This sign-in link expired or wasn't started here. Try connecting again.")
    verifier, _requested, _ = pending
    c = cfg()
    own = client is None
    client = client or _client()
    try:
        r = client.post(TOKEN_URL, data={
            "code": code, "client_id": c["client_id"], "client_secret": c["client_secret"],
            "redirect_uri": redirect_uri(), "grant_type": "authorization_code", "code_verifier": verifier,
        })
        if r.status_code != 200:
            raise RuntimeError(f"Google refused the sign-in: {_google_error(r)}")
        tok = r.json()
        granted = tok.get("scope", "")
        if READ_SCOPE not in granted:
            raise RuntimeError("Gmail read access wasn't granted. Connect again and tick the Gmail permission.")
        if not tok.get("refresh_token"):
            raise RuntimeError("Google didn't return a refresh token. Remove the app's access at "
                               "myaccount.google.com/permissions and connect again.")
        expiry = time.time() + int(tok.get("expires_in", 3600))
        settings_mod.save_google({"access_token": tok["access_token"], "token_expiry": expiry,
                                  "refresh_token": tok["refresh_token"], "scopes": granted})
        prof = client.get(f"{API}/profile", headers={"Authorization": f"Bearer {tok['access_token']}"})
        address = prof.json().get("emailAddress") if prof.status_code == 200 else None
        settings_mod.save_google({"email": address, "connected_at": dt.datetime.now(dt.timezone.utc).isoformat()})
        return address or ""
    finally:
        if own:
            client.close()


def disconnect(client: httpx.Client | None = None) -> None:
    """Revoke the grant at Google and forget the tokens (the OAuth client stays)."""
    token = cfg().get("refresh_token")
    if token:
        own = client is None
        client = client or _client()
        try:
            client.post(REVOKE_URL, params={"token": token})
        except httpx.HTTPError:
            pass  # forgetting it locally is what matters
        finally:
            if own:
                client.close()
    settings_mod.save_google({"refresh_token": None, "access_token": None, "token_expiry": None,
                              "scopes": None, "email": None, "connected_at": None})


def _google_error(r: httpx.Response) -> str:
    try:
        d = r.json()
        return d.get("error_description") or d.get("error") or str(d)[:200]
    except ValueError:
        return f"HTTP {r.status_code}"


def access_token(client: httpx.Client, force: bool = False) -> str:
    c = cfg()
    if not c.get("refresh_token"):
        raise GoogleAuthError("Gmail isn't connected.")
    if not force and c.get("access_token") and float(c.get("token_expiry") or 0) > time.time() + 60:
        return c["access_token"]
    r = client.post(TOKEN_URL, data={"client_id": c["client_id"], "client_secret": c["client_secret"],
                                     "refresh_token": c["refresh_token"], "grant_type": "refresh_token"})
    if r.status_code != 200:
        err = _google_error(r)
        if r.status_code in (400, 401) and "invalid_grant" in (r.text or ""):
            # Revoked, password changed, or a Testing-mode token past 7 days.
            settings_mod.save_google({"refresh_token": None, "access_token": None, "token_expiry": None})
            raise GoogleAuthError("Google sign-in expired or was revoked. Connect Gmail again in Settings.")
        raise RuntimeError(f"Couldn't refresh Google access: {err}")
    tok = r.json()
    settings_mod.save_google({"access_token": tok["access_token"],
                              "token_expiry": time.time() + int(tok.get("expires_in", 3600))})
    return tok["access_token"]


def _api(client: httpx.Client, method: str, path: str, **kw) -> httpx.Response:
    for attempt in range(2):
        token = access_token(client, force=attempt == 1)
        r = client.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {token}"}, **kw)
        if r.status_code != 401:
            return r
    return r


# ---------------------------------------------------------------- reading

def profile(client: httpx.Client | None = None) -> dict:
    own = client is None
    client = client or _client()
    try:
        r = _api(client, "GET", "/profile")
        if r.status_code != 200:
            raise RuntimeError(f"Gmail profile: {_google_error(r)}")
        return r.json()
    finally:
        if own:
            client.close()


def _raw(client: httpx.Client, msg_id: str) -> email.message.Message | None:
    r = _api(client, "GET", f"/messages/{msg_id}", params={"format": "raw"})
    if r.status_code != 200:
        return None
    data = r.json()
    if SKIP_LABELS & set(data.get("labelIds") or []):
        return None
    return email.message_from_bytes(base64.urlsafe_b64decode(data["raw"] + "=" * (-len(data["raw"]) % 4)))


def new_messages(cursor: str | None, days: int | None, limit: int, client: httpx.Client | None = None
                 ) -> tuple[list[tuple[str, email.message.Message]], str | None]:
    """Messages added since `cursor` (a Gmail historyId), or from the last
    `days` when there is no cursor, it has expired, or `days` is given.
    Returns (messages, new cursor)."""
    own = client is None
    client = client or _client()
    try:
        ids: list[str] = []
        new_cursor = None
        use_history = bool(cursor) and not days
        if use_history:
            page = None
            while True:
                params = {"startHistoryId": cursor, "historyTypes": "messageAdded", "maxResults": 500}
                if page:
                    params["pageToken"] = page
                r = _api(client, "GET", "/history", params=params)
                if r.status_code == 404:
                    use_history = False  # aged out: fall back to the date window
                    ids = []
                    break
                if r.status_code != 200:
                    raise RuntimeError(f"Gmail history: {_google_error(r)}")
                d = r.json()
                new_cursor = d.get("historyId") or new_cursor
                for h in d.get("history") or []:
                    for added in h.get("messagesAdded") or []:
                        m = added.get("message") or {}
                        if m.get("id") and not (SKIP_LABELS & set(m.get("labelIds") or [])):
                            ids.append(m["id"])
                page = d.get("nextPageToken")
                if not page:
                    break
        if not use_history:
            # Take the cursor before listing, so mail arriving meanwhile is
            # picked up by the next history check rather than missed.
            new_cursor = str(profile(client).get("historyId") or "") or None
            page = None
            q = f"newer_than:{days or 30}d -in:sent -in:drafts -in:chats"
            while len(ids) < limit:
                params = {"q": q, "maxResults": min(100, limit - len(ids))}
                if page:
                    params["pageToken"] = page
                r = _api(client, "GET", "/messages", params=params)
                if r.status_code != 200:
                    raise RuntimeError(f"Gmail list: {_google_error(r)}")
                d = r.json()
                ids += [m["id"] for m in d.get("messages") or []]
                page = d.get("nextPageToken")
                if not page:
                    break
        out = []
        for msg_id in list(dict.fromkeys(ids))[:limit]:
            msg = _raw(client, msg_id)
            if msg is not None:
                out.append((msg_id, msg))
        return out, new_cursor or cursor
    finally:
        if own:
            client.close()


def send(message: email.message.EmailMessage, reply_to_id: str | None = None, client: httpx.Client | None = None) -> None:
    """Send from the connected account, in the original's thread
    (`reply_to_id` is the Gmail message id of the email being answered)."""
    if not can_send():
        raise RuntimeError("Replies need send permission: reconnect Gmail with \"Allow replies\" ticked.")
    own = client is None
    client = client or _client()
    try:
        body = {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode()}
        if reply_to_id:
            r = _api(client, "GET", f"/messages/{reply_to_id}", params={"format": "minimal"})
            if r.status_code == 200 and r.json().get("threadId"):
                body["threadId"] = r.json()["threadId"]
        r = _api(client, "POST", "/messages/send", json=body)
        if r.status_code != 200:
            raise RuntimeError(f"Gmail send: {_google_error(r)}")
    finally:
        if own:
            client.close()
