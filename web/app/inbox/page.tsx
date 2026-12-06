"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { getJSON, postJSON, putJSON } from "../lib";
import { Avatar } from "../components/Avatar";

type Mail = {
  id: number; subject: string; sender: string; company: string; kind: string; received_at: string | null;
  unread: boolean; snippet: string; job_id: number | null; job: string | null; employer: string | null;
  has_draft: boolean; replied: boolean; code: string | null; to: string | null;
};
type Detail = Mail & {
  body: string; link: string | null; draft: string | null; replied_at: string | null;
  application_status: string | null; job_url: string | null; no_reply: boolean;
};
type Page = { messages: Mail[]; total: number; counts: Record<string, number>; unread: Record<string, number>; addresses: string[] };
type Watch = {
  configured: boolean; source: "google" | "imap" | null; address: string | null; watch: boolean; poll_minutes: number; last_check_at: string | null;
  next_check_at: string | null; last_error: string | null; checking: boolean; thread_alive: boolean;
  last_result: { fetched: number; new: number } | null;
};
type Summary = {
  watch: Watch; applied: { company: string; count: number; status: string }[]; applied_total: number;
  up_next: Mail[]; waiting: { job_id: number; title: string; company: string; status: string }[];
};

// Tabs map to the classifier's kinds; "applied" is a confirmation email.
const TABS: { key: string; label: string; kind?: string }[] = [
  { key: "all", label: "All" },
  { key: "interview", label: "Interview" },
  { key: "recruiter", label: "Recruiter" },
  { key: "assessment", label: "Assessment" },
  { key: "offer", label: "Offer" },
  { key: "rejection", label: "Rejection" },
  { key: "reminder", label: "Reminder" },
  { key: "applied", label: "Applied", kind: "confirmation" },
  { key: "verification", label: "Verification" },
  { key: "job_alert", label: "Job alerts" },
  { key: "drafts", label: "Drafts" },
];
const KIND_LABEL: Record<string, string> = {
  interview: "Interview", recruiter: "Recruiter", assessment: "Assessment", offer: "Offer", rejection: "Rejection",
  reminder: "Reminder", confirmation: "Applied", verification: "Verification", job_alert: "Job alert", closed: "Closed", other: "Other",
};
const KIND_TAG: Record<string, string> = {
  offer: "ok", interview: "ok", assessment: "cat", recruiter: "cat", rejection: "warn", reminder: "warn", verification: "cat",
};
const PAGE = 50;

function ago(iso: string | null): string {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "now";
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  if (s < 86400) return `${Math.floor(s / 3600)}h`;
  if (s < 86400 * 7) return `${Math.floor(s / 86400)}d`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export default function InboxPage() {
  const [tab, setTab] = useState("all");
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [address, setAddress] = useState("");
  const [page, setPage] = useState<Page | null>(null);
  const [limit, setLimit] = useState(PAGE);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const [checking, setChecking] = useState(false);
  const [checkMsg, setCheckMsg] = useState("");
  const [notice, setNotice] = useState("");

  // Debounce the search box; the filtering itself happens in SQL.
  useEffect(() => {
    const t = setTimeout(() => setQuery(q), 300);
    return () => clearTimeout(t);
  }, [q]);

  const params = useCallback(() => {
    const p = new URLSearchParams({ tab, limit: String(limit) });
    if (query.trim()) p.set("q", query.trim());
    if (address) p.set("address", address);
    return p.toString();
  }, [tab, query, address, limit]);

  const loadList = useCallback(() => getJSON<Page>(`/api/inbox?${params()}`).then((d) => {
    setPage(d);
    window.dispatchEvent(new Event("inbox-changed"));
  }), [params]);
  const loadSummary = useCallback(() => getJSON<Summary>("/api/inbox/summary").then(setSummary), []);

  useEffect(() => { loadList().catch((e) => setErr(String(e.message || e))); }, [loadList]);
  useEffect(() => { loadSummary().catch(() => {}); }, [loadSummary]);
  // The watcher checks mail in the background; refresh what's shown.
  useEffect(() => {
    const t = setInterval(() => { loadList().catch(() => {}); loadSummary().catch(() => {}); }, 60_000);
    return () => clearInterval(t);
  }, [loadList, loadSummary]);

  // Deep link: /inbox?m=<id> opens a message. Google's sign-in also lands
  // here, with the outcome in the query string.
  useEffect(() => {
    const sp = new URLSearchParams(window.location.search);
    const m = sp.get("m");
    if (m && Number(m)) setOpenId(Number(m));
    if (sp.get("google") === "connected") {
      setNotice(`Gmail connected${sp.get("address") ? ` (${sp.get("address")})` : ""}. Reading the last 30 days now; new mail is checked every few minutes.`);
      const t = setTimeout(() => { loadList().catch(() => {}); loadSummary().catch(() => {}); }, 20_000);
      window.history.replaceState(null, "", "/inbox");
      return () => clearTimeout(t);
    }
    if (sp.get("google_error")) {
      setErr(`Google sign-in didn't complete: ${sp.get("google_error")}`);
      window.history.replaceState(null, "", "/inbox");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function checkNow() {
    setChecking(true); setErr(""); setCheckMsg("");
    try {
      const r = await postJSON<{ fetched: number; new: number; updated: unknown[] }>("/api/inbox/sync", {});
      setCheckMsg(r.new ? `${r.new} new email${r.new > 1 ? "s" : ""}${r.updated.length ? `, ${r.updated.length} application updates` : ""}` : "No new email");
      await Promise.all([loadList(), loadSummary()]);
    } catch (e) { setErr((e as Error).message); }
    setChecking(false);
  }
  async function markAllRead() {
    setErr("");
    try {
      await postJSON("/api/inbox/read", { all: true, tab, q: query || undefined, address: address || undefined });
      await loadList();
    } catch (e) { setErr((e as Error).message); }
  }
  function open(id: number) {
    setOpenId(id);
    window.history.replaceState(null, "", `/inbox?m=${id}`);
  }
  const refreshSummary = useCallback(() => {
    loadSummary().catch(() => {});
    window.dispatchEvent(new Event("inbox-changed"));
  }, [loadSummary]);
  function close() {
    setOpenId(null);
    window.history.replaceState(null, "", "/inbox");
    loadList().catch(() => {});
    loadSummary().catch(() => {});
  }

  const count = (key: string) => {
    const kind = TABS.find((t) => t.key === key)?.kind || key;
    return { total: page?.counts[kind] ?? 0, unread: key === "drafts" ? 0 : page?.unread[kind] ?? 0 };
  };
  const watch = summary?.watch;
  const unreadHere = !page ? 0 : tab === "drafts" ? 0 : count(tab).unread;

  return (
    <div className="inbox">
      <section className="inbox-main" aria-label="Messages">
        {openId !== null ? (
          <Reader id={openId} onBack={close} onChanged={refreshSummary} />
        ) : (
          <>
            <div className="head">
              <div>
                <h1>Inbox</h1>
                <p>Mail from your application inbox, sorted and matched to your applications.</p>
              </div>
              <div className="inbox-actions">
                <input className="inbox-search" type="search" placeholder="Search mail" aria-label="Search mail" value={q} onChange={(e) => { setQ(e.target.value); setLimit(PAGE); }} />
                <button className="btn" onClick={checkNow} disabled={checking || !watch?.configured}>
                  {checking ? <><span className="spinner" />Checking…</> : "Check now"}
                </button>
              </div>
            </div>

            <nav className="tabs inbox-tabs" aria-label="Mail categories">
              {TABS.map((t) => {
                const c = count(t.key);
                return (
                  <button key={t.key} className={tab === t.key ? "on" : ""} aria-current={tab === t.key ? "page" : undefined}
                    onClick={() => { setTab(t.key); setLimit(PAGE); }}>
                    {t.label}{c.unread > 0 && <span className="badge" aria-label={`${c.unread} unread`}>{c.unread}</span>}
                    {t.key === "drafts" && (page?.counts.drafts ?? 0) > 0 && <span className="badge muted">{page?.counts.drafts}</span>}
                  </button>
                );
              })}
            </nav>

            <div className="toolbar inbox-toolbar">
              {(page?.addresses.length ?? 0) > 1 && (
                <select aria-label="Email address" value={address} onChange={(e) => { setAddress(e.target.value); setLimit(PAGE); }}>
                  <option value="">All addresses</option>
                  {page!.addresses.map((a) => <option key={a} value={a}>{a}</option>)}
                </select>
              )}
              <span className="sub2">{page ? `${page.total} ${page.total === 1 ? "email" : "emails"}` : ""}{checkMsg ? ` · ${checkMsg}` : ""}</span>
              <button className="btn small" style={{ marginLeft: "auto" }} onClick={markAllRead} disabled={!unreadHere}>
                Mark all read
              </button>
            </div>

            {err && <div className="banner" role="alert">{err}</div>}
            {notice && <div className="banner info" role="status">{notice}</div>}

            {!page ? (
              <div className="loading" style={{ minHeight: 240 }}>Loading mail…</div>
            ) : page.messages.length === 0 ? (
              <div className="empty">
                {!watch?.configured
                  ? <>Not watching any email yet. Sign in with Google (in the panel on the right, or in <Link className="link" href="/settings">Settings</Link>) and your job mail shows up here within a few minutes.</>
                  : query ? "No mail matches that search." : "Nothing here yet."}
              </div>
            ) : (
              <ul className="inbox-list">
                {page.messages.map((m) => (
                  <li key={m.id}>
                    <button className={`inbox-row${m.unread ? " unread" : ""}`} onClick={() => open(m.id)}>
                      <Avatar name={m.company} />
                      <span className="inbox-row-main">
                        <span className="inbox-row-top">
                          <span className="inbox-company">{m.company}</span>
                          <span className="inbox-time">
                            {ago(m.received_at)}
                            {m.unread && <span className="unread-dot" aria-label="unread" />}
                          </span>
                        </span>
                        <span className="inbox-subject">{m.subject || "(no subject)"}</span>
                        <span className="inbox-snippet">{m.snippet}</span>
                        <span className="inbox-tags">
                          <span className={`tag ${KIND_TAG[m.kind] || ""}`}>{KIND_LABEL[m.kind] || m.kind}</span>
                          {m.job && <span className="tag">{m.job}</span>}
                          {m.code && <span className="tag cat">code {m.code}</span>}
                          {m.has_draft && <span className="tag">draft</span>}
                          {m.replied && <span className="tag ok">replied</span>}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {page && page.total > page.messages.length && (
              <div style={{ textAlign: "center", marginTop: 14 }}>
                <button className="btn" onClick={() => setLimit(limit + PAGE)}>Show more</button>
              </div>
            )}
          </>
        )}
      </section>

      <aside className="inbox-side" aria-label="Inbox summary">
        <WatchCard watch={watch} onChange={() => loadSummary().catch(() => {})} />

        <div className="side-block">
          <div className="side-head">
            <h2>Applied</h2>
            <Link className="linkish" href="/queue" aria-label="All applications">All →</Link>
          </div>
          {!summary ? <p className="sub2">Loading…</p> : summary.applied.length === 0 ? (
            <p className="sub2">Companies you've applied to show up here once an application is submitted.</p>
          ) : (
            <ul className="applied-list">
              {summary.applied.map((a) => (
                <li key={a.company} title={`${a.company}: ${a.count} application${a.count > 1 ? "s" : ""} (${a.status})`}>
                  <Avatar name={a.company} size={30} />
                  <span className="applied-name">{a.company}</span>
                  {a.count > 1 && <span className="sub2">+{a.count - 1}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="side-block">
          <div className="side-head"><h2>Up next</h2></div>
          {!summary ? null : summary.up_next.length === 0 && summary.waiting.length === 0 ? (
            <p className="sub2">Nothing needs you right now. Interview invites, assessments, codes and recruiter mail from the last three weeks show up here.</p>
          ) : (
            <ul className="next-list">
              {summary.waiting.map((w) => (
                <li key={`a${w.job_id}`}>
                  <Link href={`/queue/${w.job_id}`} className="next-item">
                    <span className="tag warn">{w.status === "filled" ? "Review" : "Needs you"}</span>
                    <span><b>{w.company}</b> · {w.title}</span>
                  </Link>
                </li>
              ))}
              {summary.up_next.map((m) => (
                <li key={m.id}>
                  <button className="next-item" onClick={() => open(m.id)}>
                    <span className={`tag ${KIND_TAG[m.kind] || ""}`}>{KIND_LABEL[m.kind] || m.kind}</span>
                    <span><b>{m.company}</b> · {m.subject}</span>
                    <span className="sub2">{ago(m.received_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
    </div>
  );
}

function WatchCard({ watch, onChange }: { watch: Watch | undefined; onChange: () => void }) {
  const [err, setErr] = useState("");
  if (!watch) return <div className="side-block"><p className="sub2">Loading…</p></div>;

  async function save(patch: Partial<Pick<Watch, "watch" | "poll_minutes">>) {
    setErr("");
    try { await putJSON("/api/settings", { inbox: patch }); onChange(); }
    catch (e) { setErr((e as Error).message); }
  }

  if (!watch.configured) return <ConnectCard />;
  const on = watch.watch && watch.thread_alive;
  return (
    <div className="side-block">
      <h2>Email monitoring</h2>
      <p className="watch-status">
        <span className={`status-dot ${watch.last_error ? "bad" : on ? "on" : "off"}`} />
        {watch.last_error ? "Last check failed" : on ? (watch.checking ? "Checking now…" : `Watching ${watch.address}`) : "Paused"}
        {watch.source === "google" && <span className="tag" style={{ marginLeft: "auto" }}>Gmail</span>}
      </p>
      {watch.last_error && <p className="sub2" role="alert">{watch.last_error}{/connect gmail again/i.test(watch.last_error) && <> <Link className="link" href="/settings">Reconnect</Link></>}</p>}
      <p className="sub2">
        {watch.last_check_at ? `Checked ${ago(watch.last_check_at)} ago` : "Not checked yet"}
        {on && watch.next_check_at ? ` · next in ${Math.max(0, Math.round((new Date(watch.next_check_at).getTime() - Date.now()) / 60000))}m` : ""}
      </p>
      <div className="watch-controls">
        <label className="check">
          <input type="checkbox" checked={watch.watch} onChange={(e) => save({ watch: e.target.checked })} />
          <span>Check automatically</span>
        </label>
        <select aria-label="Check every" value={watch.poll_minutes} onChange={(e) => save({ poll_minutes: Number(e.target.value) })} disabled={!watch.watch}>
          {[2, 5, 10, 15, 30, 60].map((m) => <option key={m} value={m}>every {m} min</option>)}
        </select>
      </div>
      {!watch.thread_alive && <p className="sub2">The background watcher isn't running; restart the web service.</p>}
      {err && <p className="sub2" role="alert">{err}</p>}
    </div>
  );
}

function ConnectCard() {
  const [g, setG] = useState<{ has_client: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { getJSON<{ google: { has_client: boolean } }>("/api/settings").then((s) => setG(s.google)).catch(() => {}); }, []);

  async function connect() {
    setBusy(true); setErr("");
    try { const r = await postJSON<{ url: string }>("/api/google/connect", {}); window.location.href = r.url; }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  }
  return (
    <div className="side-block">
      <h2>Email monitoring</h2>
      <p className="watch-status"><span className="status-dot off" /> Not connected</p>
      <p className="sub2">Sign in with Google and the app watches your Gmail for job mail: it checks every few minutes, sorts it here and moves your applications forward. Read-only, job mail only.</p>
      {g?.has_client ? (
        <button className="btn primary" style={{ marginTop: 10 }} onClick={connect} disabled={busy}>{busy ? "Opening Google…" : "Sign in with Google"}</button>
      ) : (
        <Link className="btn primary" style={{ marginTop: 10, display: "inline-block", textDecoration: "none" }} href="/settings">Set up Google sign-in</Link>
      )}
      <p className="sub2" style={{ marginTop: 8 }}>Not on Gmail? <Link className="link" href="/settings">Use IMAP instead</Link>.</p>
      {err && <p className="sub2" role="alert">{err}</p>}
    </div>
  );
}

function Reader({ id, onBack, onChanged }: { id: number; onBack: () => void; onChanged: () => void }) {
  const [m, setM] = useState<Detail | null>(null);
  const [err, setErr] = useState("");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const back = useRef<HTMLButtonElement>(null);
  // Held in a ref so a parent re-render doesn't refetch (and re-mark) the message.
  const changed = useRef(onChanged);
  changed.current = onChanged;

  useEffect(() => {
    setM(null); setErr(""); setNote("");
    getJSON<Detail>(`/api/inbox/${id}`).then((d) => { setM(d); setDraft(d.draft || ""); changed.current(); })
      .catch((e) => setErr(String(e.message || e)));
    back.current?.focus();
  }, [id]);

  async function makeDraft() {
    setBusy("draft"); setErr(""); setNote("");
    try { const r = await postJSON<{ draft: string }>(`/api/inbox/${id}/draft`, {}); setDraft(r.draft); setNote("Draft ready. Check it, fill any [brackets], then send."); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function saveDraft() {
    setBusy("save"); setErr("");
    try { await putJSON(`/api/inbox/${id}/draft`, { text: draft }); setNote("Draft saved."); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function send() {
    if (!m) return;
    if (!window.confirm(`Send this reply to ${m.sender}?`)) return;
    setBusy("send"); setErr("");
    try {
      const r = await postJSON<{ to: string }>(`/api/inbox/${id}/send`, { text: draft });
      setNote(`Sent to ${r.to}.`);
      setM({ ...m, replied: true, replied_at: new Date().toISOString() });
      changed.current();
    } catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function markUnread() {
    try { await postJSON(`/api/inbox/${id}/unread`, {}); onBack(); }
    catch (e) { setErr((e as Error).message); }
  }

  const placeholders = /\[[^\]]{3,60}\]/.test(draft);
  return (
    <article className="reader">
      <div className="toolbar" style={{ marginBottom: 14 }}>
        <button ref={back} className="btn small" onClick={onBack}>← Inbox</button>
        {m && <button className="btn small" onClick={markUnread}>Mark unread</button>}
      </div>
      {err && <div className="banner" role="alert">{err}</div>}
      {!m ? (!err && <div className="loading">Loading…</div>) : (
        <>
          <div className="reader-head">
            <Avatar name={m.company} size={44} />
            <div>
              <h1 className="reader-subject">{m.subject || "(no subject)"}</h1>
              <p className="sub2">
                <b className="reader-company">{m.company}</b> · {m.sender}
                {m.received_at ? ` · ${new Date(m.received_at).toLocaleString()}` : ""}
                {m.to ? ` · to ${m.to}` : ""}
              </p>
              <div className="inbox-tags">
                <span className={`tag ${KIND_TAG[m.kind] || ""}`}>{KIND_LABEL[m.kind] || m.kind}</span>
                {m.job_id && (
                  <Link className="tag" href={`/queue/${m.job_id}`}>
                    {m.job} at {m.employer}{m.application_status ? ` · ${m.application_status}` : ""}
                  </Link>
                )}
                {m.replied && <span className="tag ok">replied</span>}
              </div>
            </div>
          </div>

          {(m.code || m.link) && (
            <div className="banner info reader-code">
              {m.code && <span>Verification code <b className="mono">{m.code}</b>{" "}
                <button className="btn small" onClick={() => navigator.clipboard.writeText(m.code!).then(() => setNote("Code copied."))}>Copy</button></span>}
              {m.link && <a className="btn small" href={m.link} target="_blank" rel="noreferrer noopener">Open verification link ↗</a>}
            </div>
          )}

          <div className="reader-body">{m.body}</div>

          <div className="card reply">
            <h3>Reply</h3>
            {m.no_reply ? (
              <p className="cap">This came from a no-reply address, so a reply would bounce. If it asks you to do something, use the link in the email.</p>
            ) : (
              <>
                <p className="cap">Draft a reply from your profile facts, edit it, then send it from your application inbox. Nothing is sent until you press Send.</p>
                <textarea aria-label="Reply" rows={8} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="Write a reply, or let the model draft one." />
                <div className="toolbar" style={{ marginTop: 10, marginBottom: 0 }}>
                  <button className="btn" onClick={makeDraft} disabled={!!busy}>{busy === "draft" ? <><span className="spinner" />Drafting…</> : draft ? "Redraft" : "Draft a reply"}</button>
                  <button className="btn" onClick={saveDraft} disabled={!!busy || !draft.trim()}>Save draft</button>
                  <button className="btn primary" onClick={send} disabled={!!busy || !draft.trim() || placeholders}>{busy === "send" ? "Sending…" : "Send"}</button>
                  {placeholders && <span className="sub2">Fill in the [bracketed] parts first.</span>}
                  {note && <span className="tag ok" role="status">{note}</span>}
                </div>
              </>
            )}
          </div>
        </>
      )}
    </article>
  );
}
