"""Read the dedicated application inbox: classify ATS mail, match it to an
application, move the tracker forward, and hand verification codes to the
agent while it is signing up or applying.

The inbox is a separate address used only for applications (the user's choice
over reading personal mail), so everything in it is fair game, and nothing
leaves this machine: IMAP over TLS with an app password, parsing and
classification in Python. The mailbox is opened read-only; read/unread state
lives in the database, so the app never marks mail read behind the user's back.

Classification is rule-based and ordered: a rejection often says "thank you for
applying" too, so rejection and closure are checked before confirmation, and an
offer before an interview invite. Job alerts go first: they are full of
"apply now" and "interview" and would otherwise land anywhere.

Two ways in: Gmail connected with Google sign-in (OAuth, `gmail.py`; the
default), or any IMAP mailbox with an app password. A Google account may be
the user's everyday mail, so with Gmail only job mail is kept: anything the
classifier calls "other" and that matches no application is skipped, never
stored.

A background watcher (`start()`, run by the API process) checks every few
minutes. Each check asks the server only for UIDs above the last one seen, so
an idle check is one small IMAP round trip, not a re-download of 30 days.
"""

from __future__ import annotations

import datetime as dt
import email
import imaplib
import json
import re
import smtplib
import ssl
import threading
import time
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from pathlib import Path

from bs4 import BeautifulSoup

from . import settings as settings_mod
from .db import Application, Employer, InboxMessage, Job, session, utcnow

STATE = Path(__file__).resolve().parents[2] / "data" / "inbox_state.local.json"
BODY_CAP = 50_000
FIRST_SYNC_DAYS = 30
MAX_PER_SYNC = 300

KINDS = ["verification", "job_alert", "rejection", "closed", "offer", "assessment", "interview",
         "reminder", "recruiter", "confirmation", "other"]

_RULES: list[tuple[str, re.Pattern]] = [
    ("verification", re.compile(
        r"verif(y|ication)|confirm (your )?(e-?mail|account)|activate (your )?account|one[- ]time (pass)?code|"
        r"security code|sign[- ]in code|passcode", re.I)),
    ("job_alert", re.compile(
        r"job alert|new jobs? (for you|matching|that match)|jobs? (you may|you might) (be interested|like)|"
        r"recommended jobs|jobs similar to|new (positions|openings|opportunities) (matching|for you)|"
        r"based on your (job )?(search|preferences|profile)", re.I)),
    ("rejection", re.compile(
        r"unfortunately|not (be )?(moving|move) forward|decided (to )?(move|pursue|proceed) (forward )?with other|"
        r"other candidates|will not be (moving|proceeding)|not selected|regret to inform|no longer under consideration", re.I)),
    ("closed", re.compile(
        r"(position|role|job|requisition|posting) (has been |was |is )?(closed|cancel+ed|filled|no longer available)|"
        r"we have closed", re.I)),
    ("offer", re.compile(r"offer letter|pleased to (extend|offer)|extend (you )?an offer|job offer|offer of employment", re.I)),
    ("assessment", re.compile(
        r"assessment|hackerrank|codility|codesignal|coderpad|take[- ]home|coding (challenge|exercise|test)|online test|"
        r"skills test|karat", re.I)),
    ("interview", re.compile(
        r"interview|schedule (a|your) (call|time|chat|conversation)|your availability|phone screen|recruiter (call|screen)|"
        r"meet (with )?the team|next steps", re.I)),
    ("reminder", re.compile(
        r"(complete|finish) your application|incomplete application|you (have not|haven't) (completed|finished)|"
        r"application (is )?(incomplete|in progress|pending your)|still interested|don't forget|reminder", re.I)),
    ("recruiter", re.compile(
        r"came across your (profile|resume|background)|reaching out (about|regarding|because)|"
        r"would you be (open|interested)|i('m| am) a (technical )?recruiter|recruiter (at|with|for)|"
        r"a role (that|which) (might|may)|your background (is|looks)", re.I)),
    ("confirmation", re.compile(
        r"thank(s| you) for (applying|your (application|interest))|application (was |has been )?(received|submitted)|"
        r"we('ve| have) received your application|received your application|thank you for considering", re.I)),
]

# Forward-only pipeline: an email can move an application on, never back
# (a late "we received your application" must not undo an interview).
_RANK = {"filled": 0, "needs_user": 0, "submitting": 0, "error": 0, "submitted": 1, "assessment": 2, "interview": 3, "offer": 4}
_STATUS_FOR = {"confirmation": "submitted", "assessment": "assessment", "interview": "interview", "offer": "offer",
               "rejection": "rejected", "closed": "closed"}
_TERMINAL = {"rejected", "closed", "withdrawn"}

_CODE = re.compile(r"(?:code|passcode|pin)[^A-Za-z0-9]{0,20}([A-Z0-9]{4,8})\b|\b(\d{6})\b", re.I)
_LINK = re.compile(r"https?://[^\s\"'<>]+", re.I)
# Senders that are a platform, not the employer: their domain says nothing
# about who is hiring, so the company comes from the display name instead.
_PLATFORM = re.compile(
    r"greenhouse|lever\.co|ashbyhq|myworkday|workday|icims|smartrecruiters|taleo|successfactors|jobvite|"
    r"oraclecloud|gmail\.com|outlook\.com|yahoo\.com|hotmail\.com|linkedin\.com|indeed\.com|hire\.|recruiting\.", re.I)
_SENDER_NOISE = re.compile(
    r"\b(talent acquisition|recruiting|recruitment|careers?|jobs?|hiring( team)?|hr|human resources|no[- ]?reply|"
    r"do not reply|notifications?|team|via \w+)\b|[()\[\]]", re.I)

_lock = threading.Lock()
_thread: threading.Thread | None = None


def _decode(v: str | None) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return v or ""


def _body(msg: email.message.Message) -> str:
    texts, htmls = [], []
    for part in msg.walk() if msg.is_multipart() else [msg]:
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        (htmls if ctype == "text/html" else texts).append(text)
    if texts:
        return "\n".join(texts)
    return "\n".join(BeautifulSoup(h, "html.parser").get_text("\n") for h in htmls)


def classify(subject: str, body: str) -> str:
    text = f"{subject}\n{body[:6000]}"
    for kind, pat in _RULES:
        if pat.search(text):
            return kind
    return "other"


def extract_code(subject: str, body: str) -> tuple[str | None, str | None]:
    """(code, verification link) from a verification email."""
    text = f"{subject}\n{body}"
    code = None
    for m in _CODE.finditer(text):
        cand = m.group(1) or m.group(2)
        # Skip things that look like years or ZIPs in a footer.
        if cand and not re.fullmatch(r"(19|20)\d\d", cand):
            code = cand
            break
    link = next((u.rstrip(".,)") for u in _LINK.findall(body) if re.search(r"verif|confirm|activat|validate|token", u, re.I)), None)
    return code, link


def _words(text: str) -> set[str]:
    stop = {"inc", "llc", "corp", "corporation", "the", "of", "and", "company", "co", "services", "usa", "us", "group", "lp"}
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in stop}


# Words that appear in many employers' names, so seeing one says nothing about
# which employer an email is from (a newsletter mentioning "Queen Mary
# University" is not about the University of Rochester).
_GENERIC_NAME = {"university", "college", "institute", "school", "health", "hospital", "medical", "center",
                 "centre", "research", "foundation", "national", "american", "international", "global",
                 "technology", "technologies", "solutions", "systems", "group", "bank", "trustees",
                 "state", "city", "county", "regents", "board", "labs", "laboratory", "sciences"}


def _distinct(name: str) -> set[str]:
    return {w for w in _words(name) if w not in _GENERIC_NAME}


def match_application(sender: str, subject: str, body: str, apps: list[dict]) -> int | None:
    """The job id this email is about, or None.

    Needs real identity evidence, not word overlap: the employer's own email
    domain; a distinctive word of its name (not "university") in the sender or
    subject; or all its distinctive name words in the body *and* the job
    title there too. Among the applications that pass, the best scored wins."""
    _, addr = parseaddr(sender)
    domain = addr.split("@")[-1].lower() if "@" in addr else ""
    head = f"{sender} {subject}".lower()
    text = f"{head} {body[:4000]}".lower()
    best, best_score = None, 0.0
    for a in apps:
        distinct = _distinct(a["employer"])
        found = lambda w, t: bool(re.search(rf"\b{re.escape(w)}\b", t))
        own_domain = bool(a.get("domain")) and domain.endswith(a["domain"].lower())
        in_head = any(found(w, head) for w in distinct)
        title_words = _words(a["title"]) - _GENERIC_NAME
        title_hit = sum(1 for w in title_words if found(w, text)) / len(title_words) if title_words else 0.0
        in_body = bool(distinct) and all(found(w, text) for w in distinct) and title_hit >= 0.6
        if not (own_domain or in_head or in_body):
            continue
        score = (3 if own_domain else 0) + (2 if in_head else 0) + (1 if in_body else 0) + title_hit
        if score > best_score:
            best, best_score = a["job_id"], score
    return best


def _bulk(msg: email.message.Message) -> bool:
    """Mailing-list or marketing mail (an unsubscribe header, or bulk
    precedence). An application's own emails are one-to-one."""
    return bool(msg.get("List-Unsubscribe")) or (msg.get("Precedence") or "").lower() in ("bulk", "list", "junk")


def company_of(sender: str, employer: str | None = None) -> str:
    """Who an email is from, as a company.

    - The sender's display name when it names the matched employer: the
      sender says "Princeton University", the LCA record says "The Trustees
      of Princeton University".
    - Else the matched employer, without legal suffixes.
    - Else the display name without "Talent Acquisition"/"no-reply" noise,
      unless it is a person writing from their company address
      (jane.doe@roche.com), when the domain says more ("Roche").
    - Else the domain ("careers@epri.com" -> "EPRI").
    """
    from .networking import company_name

    name, addr = parseaddr(sender)
    local, _, host = addr.lower().partition("@")
    clean = re.sub(r"\s+", " ", _SENDER_NOISE.sub(" ", name)).strip(" -|,.@")
    if employer:
        emp = re.sub(r"^the trustees of ", "", company_name(employer), flags=re.I)
        if clean and _words(clean) & _words(emp):
            return clean
        return emp
    parts = [p for p in host.split(".") if p not in ("com", "org", "edu", "net", "io", "co", "gov", "mail", "email", "us")]
    stem = parts[-1] if parts else host
    from_domain = (stem.upper() if len(stem) <= 4 else stem.capitalize()) if stem else ""
    words = re.findall(r"[a-z]+", clean.lower())
    person = len(words) >= 2 and sum(w in local for w in words) >= 2
    if clean and len(clean) >= 2 and "@" not in clean and not (person and from_domain and not _PLATFORM.search(host)):
        return clean
    return from_domain or name or "Unknown"


def _employer_domains() -> dict[str, tuple[int, str]]:
    with session() as s:
        return {e.domain.lower().removeprefix("www."): (e.id, e.name)
                for e in s.query(Employer.id, Employer.name, Employer.domain).filter(Employer.domain.isnot(None))}


def _employer_for(sender: str, domains: dict[str, tuple[int, str]]) -> tuple[int, str] | None:
    _, addr = parseaddr(sender)
    host = addr.split("@")[-1].lower() if "@" in addr else ""
    if not host or _PLATFORM.search(host):
        return None
    parts = host.split(".")
    # mail.princeton.edu -> princeton.edu
    for i in range(len(parts) - 1):
        hit = domains.get(".".join(parts[i:]))
        if hit:
            return hit
    return None


# ---------------------------------------------------------------- IMAP

def _cfg() -> dict:
    return settings_mod.load().get("inbox") or {}


def source() -> str | None:
    """Where mail comes from: "google" (Gmail via sign-in), "imap", or None."""
    from . import gmail

    if gmail.connected():
        return "google"
    c = _cfg()
    return "imap" if c.get("address") and c.get("password") else None


def configured() -> bool:
    return source() is not None


def _connect():
    cfg = _cfg()
    if not (cfg.get("address") and cfg.get("password")):
        raise RuntimeError("No application inbox set up. Add one in Settings.")
    m = imaplib.IMAP4_SSL(cfg.get("imap_host") or "imap.gmail.com", 993, timeout=30)
    m.login(cfg["address"], cfg["password"])
    m.select("INBOX", readonly=True)
    return m


def _state() -> dict:
    try:
        return json.loads(STATE.read_text()) if STATE.exists() else {}
    except ValueError:
        return {}


def _save_state(**kw) -> None:
    st = {**_state(), **kw}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, default=str))


def _uidvalidity(m) -> str | None:
    try:
        typ, data = m.response("UIDVALIDITY")
        return data[0].decode() if data and data[0] else None
    except Exception:
        return None


def _fetch_new(m, since_days: int | None) -> tuple[list[tuple[str, email.message.Message]], int | None]:
    """Messages newer than the last UID seen (or from the last `since_days`
    when there is no usable UID). Returns (messages, highest UID)."""
    st = _state()
    validity = _uidvalidity(m)
    last = st.get("last_uid") if st.get("uidvalidity") == validity else None
    incremental = bool(last) and not since_days
    if incremental:
        typ, data = m.uid("search", None, f"UID {int(last) + 1}:*")
    else:
        days = since_days or FIRST_SYNC_DAYS
        since = dt.date.today() - dt.timedelta(days=days)
        typ, data = m.uid("search", None, f'(SINCE "{since.strftime("%d-%b-%Y")}")')
    if typ != "OK":
        return [], last
    # "UID n:*" always returns the newest message, even when it is <= n.
    uids = [u for u in (data[0] or b"").split() if not incremental or int(u) > int(last)][-MAX_PER_SYNC:]
    out = []
    for uid in uids:
        typ, msg_data = m.uid("fetch", uid, "(RFC822)")
        if typ == "OK" and msg_data and msg_data[0]:
            out.append((uid.decode(), email.message_from_bytes(msg_data[0][1])))
    top = max([int(u) for u in uids], default=int(last) if last else None)
    if validity:
        _save_state(uidvalidity=validity)
    return out, top


def _live_apps() -> list[dict]:
    with session() as s:
        rows = s.query(Application).join(Job).all()
        return [
            {"job_id": a.job_id, "status": a.status, "employer": a.job.employer.name,
             "domain": a.job.employer.domain, "title": a.job.title}
            for a in rows
        ]


def _to_addr(msg: email.message.Message) -> str | None:
    for header in ("Delivered-To", "X-Original-To", "To"):
        addrs = [a for _, a in getaddresses(msg.get_all(header, [])) if a]
        if addrs:
            return addrs[0].lower()[:300]
    return None


def ingest_message(uid: str, msg: email.message.Message, apps: list[dict],
                   domains: dict[str, tuple[int, str]] | None = None, job_mail_only: bool = False) -> dict | None:
    """Store one email (once) and apply it to the tracker. Returns a summary.
    With `job_mail_only`, mail that is neither job-related nor about an
    application is dropped without being stored."""
    message_id = (msg.get("Message-ID") or f"uid-{uid}").strip()
    subject, sender = _decode(msg.get("Subject")), _decode(msg.get("From"))
    try:
        received = parsedate_to_datetime(msg.get("Date")) if msg.get("Date") else utcnow()
    except Exception:
        received = utcnow()
    body = _body(msg)
    kind = classify(subject, body)
    code, link = extract_code(subject, body) if kind == "verification" else (None, None)
    job_id = match_application(sender, subject, body, apps) if kind != "job_alert" else None
    # A newsletter that mentions "interviews" is not an interview invite:
    # bulk mail only counts as status news when it's about an application.
    if not job_id and _bulk(msg) and kind in ("rejection", "closed", "offer", "assessment", "interview", "confirmation", "reminder"):
        kind = "other"
    emp = _employer_for(sender, domains if domains is not None else _employer_domains())
    # Not the sender's domain alone: an Amazon order email comes from an
    # employer's domain too, and is exactly the personal mail to leave alone.
    if job_mail_only and kind == "other" and not job_id:
        return None
    matched = next((a["employer"] for a in apps if a["job_id"] == job_id), None)
    with session() as s:
        if s.query(InboxMessage).filter_by(message_id=message_id).one_or_none():
            return None
        s.add(InboxMessage(message_id=message_id, uid=uid, sender=sender[:300], subject=subject[:500],
                           received_at=received, kind=kind, job_id=job_id, code=code, link=link,
                           snippet=re.sub(r"\s+", " ", body)[:500], body=body[:BODY_CAP],
                           to_addr=_to_addr(msg), company=company_of(sender, matched or (emp[1] if emp else None))[:300],
                           employer_id=emp[0] if emp else None))
        update = None
        if job_id and kind in _STATUS_FOR:
            app = s.query(Application).filter_by(job_id=job_id).one_or_none()
            new = _STATUS_FOR[kind]
            if app and app.status not in _TERMINAL:
                forward = new in _TERMINAL or _RANK.get(new, 0) > _RANK.get(app.status, 0)
                if forward:
                    app.events = (app.events or []) + [{"at": received.isoformat(), "status": new,
                                                        "text": f"email: {subject[:200]}", "by": "email"}]
                    app.status = new
                    if new == "submitted" and not app.submitted_at:
                        app.submitted_at = received
                    update = new
                app.log = (app.log or []) + [f"email ({kind}): {subject[:120]}"]
        s.commit()
    return {"kind": kind, "job_id": job_id, "subject": subject, "status": update}


def rematch() -> dict:
    """Re-check which application each stored email is about, with the
    current matching rules. Links only: it doesn't undo status changes an
    email already made (the application's timeline shows those)."""
    apps = _live_apps()
    changed = []
    with session() as s:
        rows = s.query(InboxMessage).all()
        for m in rows:
            new = match_application(m.sender, m.subject, m.body or m.snippet or "", apps) if m.kind != "job_alert" else None
            if new != m.job_id:
                changed.append({"id": m.id, "subject": m.subject[:80], "from": m.job_id, "to": new})
                m.job_id = new
        s.commit()
    return {"checked": len(rows), "changed": changed}


def sync(days: int | None = None) -> dict:
    """Pull new mail and apply it. With `days`, re-read that window (safe:
    each message is stored once, by Message-ID); without, only mail that
    arrived since the last check."""
    with _lock:
        started = utcnow()
        src = source()
        top = cursor = None
        try:
            if src == "google":
                from . import gmail

                got, cursor = gmail.new_messages(_state().get("gmail_history_id"), days, MAX_PER_SYNC)
                msgs = [(f"g:{mid}", msg) for mid, msg in got]
            else:
                m = _connect()
                try:
                    msgs, top = _fetch_new(m, days)
                finally:
                    try:
                        m.logout()
                    except Exception:
                        pass
            apps, domains = _live_apps(), _employer_domains()
            results = [r for uid, msg in msgs
                       if (r := ingest_message(uid, msg, apps, domains, job_mail_only=src == "google"))]
        except Exception as exc:
            _save_state(last_check_at=started.isoformat(), last_error=str(exc)[:300])
            raise
        out = {
            "fetched": len(msgs), "new": len(results),
            "updated": [r for r in results if r["status"]],
            "by_kind": {k: sum(1 for r in results if r["kind"] == k) for k in KINDS if any(r["kind"] == k for r in results)},
        }
        if src == "google":
            _save_state(last_check_at=started.isoformat(), last_error=None, last_result=out, gmail_history_id=cursor)
        else:
            prev = _state().get("last_uid")
            _save_state(last_check_at=started.isoformat(), last_error=None, last_result=out,
                        last_uid=max(int(top or 0), int(prev or 0)) or None)
        return out


def wait_for_code(since: dt.datetime, hint: str | None = None, timeout: int = 180, poll: int = 10) -> dict | None:
    """Wait for a verification email that arrived after `since` (optionally
    mentioning `hint`, e.g. the employer) and return its code and link."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            sync()
        except Exception:
            pass
        with session() as s:
            q = (s.query(InboxMessage).filter(InboxMessage.kind == "verification", InboxMessage.received_at >= since)
                 .order_by(InboxMessage.received_at.desc()))
            for row in q.limit(10):
                blob = f"{row.sender} {row.subject} {row.snippet}".lower()
                if hint and not any(w in blob for w in _words(hint)):
                    continue
                if row.code or row.link:
                    return {"code": row.code, "link": row.link, "subject": row.subject}
        time.sleep(poll)
    return None


def test_connection() -> dict:
    if source() == "google":
        from . import gmail

        p = gmail.profile()
        return {"ok": True, "messages": p.get("messagesTotal"), "address": p.get("emailAddress")}
    m = _connect()
    try:
        typ, data = m.search(None, "ALL")
        return {"ok": True, "messages": len((data[0] or b"").split()) if typ == "OK" else None}
    finally:
        m.logout()


# ---------------------------------------------------------------- watcher

def watch_settings() -> dict:
    c = _cfg()
    return {"watch": c.get("watch", True) is not False, "poll_minutes": int(c.get("poll_minutes") or 5)}


def status() -> dict:
    st, w = _state(), watch_settings()
    last = st.get("last_check_at")
    nxt = None
    if last and w["watch"] and configured():
        nxt = (dt.datetime.fromisoformat(last) + dt.timedelta(minutes=w["poll_minutes"])).isoformat()
    src = source()
    return {"configured": src is not None, "source": src, "address": settings_mod.application_email(), **w,
            "last_check_at": last, "next_check_at": nxt, "last_error": st.get("last_error"),
            "last_result": st.get("last_result"), "checking": _lock.locked(),
            "thread_alive": bool(_thread and _thread.is_alive())}


def _loop() -> None:
    while True:
        try:
            w = watch_settings()
            if w["watch"] and configured():
                last = _state().get("last_check_at")
                due = not last or utcnow() - dt.datetime.fromisoformat(last) >= dt.timedelta(minutes=w["poll_minutes"])
                if due and not _lock.locked():
                    sync()
        except Exception:
            pass  # recorded in the state file by sync(); try again next tick
        time.sleep(30)


def start() -> None:
    """Start the watcher once per process."""
    global _thread
    if _thread and _thread.is_alive():
        return
    _thread = threading.Thread(target=_loop, name="inbox-watch", daemon=True)
    _thread.start()


# ---------------------------------------------------------------- replies

_REPLY_SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string"}},
    "required": ["reply"],
    "additionalProperties": False,
}

_REPLY_SYSTEM = """You draft a job seeker's reply to an email about their job \
applications. Write only the reply body: a greeting, a few short sentences, and \
a sign-off with the candidate's name.

Rules:
- Use only the candidate facts given. Never invent experience, dates, numbers \
or commitments.
- When the email asks for availability, times, a phone number or anything the \
facts don't contain, leave a bracketed placeholder like [your availability] for \
the candidate to fill in. Never make one up.
- Never accept or decline an offer, and never agree to salary or start dates: \
thank them and say the candidate will follow up.
- Sign off with the candidate's name exactly as given.
- Plain, warm and brief. No subject line."""


def draft_reply(message_id: int, profile_id: str | None = None) -> str:
    from . import llm
    from . import profile as profile_mod

    prof = profile_mod.load(profile_id)
    name = profile_mod.full_name(prof.contact)
    with session() as s:
        row = s.get(InboxMessage, message_id)
        if row is None:
            raise KeyError(message_id)
        job = s.get(Job, row.job_id) if row.job_id else None
        context = f"ROLE: {job.title} at {job.employer.name}\n" if job else ""
        user = (f"{context}EMAIL FROM: {row.sender}\nSUBJECT: {row.subject}\n\n{(row.body or row.snippet)[:5000]}\n\n"
                f"CANDIDATE: {profile_mod.full_name(prof.contact)}\nFACTS:\n" + "\n".join(f"- {f.text}" for f in prof.facts[:40]))
    data = llm.complete_json(_REPLY_SYSTEM, user, _REPLY_SCHEMA, max_tokens=1200, thinking=False)
    text = (data.get("reply") or "").strip()
    # The model is given the name but sometimes signs "[NAME]" anyway.
    if name:
        text = re.sub(r"\[(your |candidate'?s? )?(full )?name\]", name, text, flags=re.I)
    with session() as s:
        s.get(InboxMessage, message_id).draft = text
        s.commit()
    return text


def _smtp_host(cfg: dict) -> str:
    if cfg.get("smtp_host"):
        return cfg["smtp_host"]
    imap = cfg.get("imap_host") or "imap.gmail.com"
    return re.sub(r"^imap\.", "smtp.", imap) if imap.startswith("imap.") else imap


def send_reply(message_id: int, text: str) -> dict:
    """Send a reply from the application inbox, threaded under the original.
    Only ever called from an explicit Send click."""
    cfg = _cfg()
    src = source()
    if src is None:
        raise RuntimeError("No application inbox set up. Add one in Settings.")
    with session() as s:
        row = s.get(InboxMessage, message_id)
        if row is None:
            raise KeyError(message_id)
        _, to = parseaddr(row.sender)
        if not to or re.search(r"no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply", to, re.I):
            raise RuntimeError("This email came from a no-reply address, so a reply would bounce.")
        subject = row.subject if row.subject.lower().startswith("re:") else f"Re: {row.subject}"
        original_id, uid = row.message_id, row.uid or ""
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings_mod.application_email(), to, subject
    msg["Message-ID"] = make_msgid()
    if original_id and not original_id.startswith("uid-"):
        msg["In-Reply-To"], msg["References"] = original_id, original_id
    msg.set_content(text)
    if src == "google":
        from . import gmail

        gmail.send(msg, reply_to_id=uid[2:] if uid.startswith("g:") else None)
    else:
        with smtplib.SMTP_SSL(_smtp_host(cfg), 465, context=ssl.create_default_context(), timeout=30) as smtp:
            smtp.login(cfg["address"], cfg["password"])
            smtp.send_message(msg)
    with session() as s:
        row = s.get(InboxMessage, message_id)
        row.replied_at, row.draft = utcnow(), text
        s.commit()
    return {"sent": True, "to": to}
