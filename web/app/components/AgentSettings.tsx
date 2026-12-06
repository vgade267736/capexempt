"use client";
import { useEffect, useState } from "react";
import { getJSON, postJSON, putJSON } from "../lib";

type Autopilot = {
  enabled: boolean; daily_cap: number; min_match: number; interval_minutes: number; profile: string | null;
  running: boolean; applied_today: number; next_run: string | null; thread_alive: boolean;
  last_run: { started: string; finished?: string; applied: { job_id: number; status: string }[]; log: string[]; skipped?: string } | null;
};
type Inbox = { address: string; imap_host: string; smtp_host: string; has_password: boolean };
type Google = { has_client: boolean; client_id: string; connected: boolean; email: string | null; can_send: boolean; allow_send: boolean };

// Autopilot, the dedicated application inbox, and the ATS account password.
// Each saves on its own so a half-filled inbox form can't block the rest.
export function AgentSettings() {
  return (
    <>
      <AutopilotCard />
      <GoogleCard />
      <InboxCard />
      <AtsPasswordCard />
    </>
  );
}

function AutopilotCard() {
  const [a, setA] = useState<Autopilot | null>(null);
  const [profiles, setProfiles] = useState<{ id: string; name: string }[]>([]);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = () => getJSON<Autopilot>("/api/autopilot").then(setA);
  useEffect(() => {
    load().catch((e) => setErr(String(e.message || e)));
    getJSON<{ id: string; name: string }[]>("/api/profiles").then(setProfiles).catch(() => {});
  }, []);
  useEffect(() => {
    if (!a?.running) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [a?.running]);

  if (!a) return <div className="card" style={{ marginTop: 14 }}>{err || "Loading autopilot…"}</div>;

  async function save(patch: Partial<Autopilot>) {
    setErr("");
    try { setA(await putJSON<Autopilot>("/api/autopilot", patch)); setMsg("Saved."); setTimeout(() => setMsg(""), 2000); }
    catch (e) { setErr((e as Error).message); }
  }
  async function runNow() {
    setErr("");
    try { await postJSON("/api/autopilot/run", {}); setTimeout(load, 800); }
    catch (e) { setErr((e as Error).message); }
  }

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h3>Autopilot</h3>
      <p className="cap">
        Every {a.interval_minutes} minutes: check your application inbox, re-crawl job boards (fast boards every cycle, Workday daily),
        and autofill the best new matches, up to a daily cap. It follows your submit mode, so with "Review before submit" on, it
        only prepares applications for you to send.
      </p>
      <label className="check top">
        <input type="checkbox" checked={a.enabled} onChange={(e) => save({ enabled: e.target.checked })} />
        <span><b>{a.enabled ? "Autopilot is on" : "Autopilot is off"}</b>{a.enabled && a.next_run ? ` · next run ${new Date(a.next_run).toLocaleTimeString()}` : ""}</span>
      </label>
      <div className="field-grid" style={{ marginTop: 10 }}>
        <label className="field"><span>Applications per day</span>
          <input type="text" inputMode="numeric" defaultValue={a.daily_cap} onBlur={(e) => save({ daily_cap: Number(e.target.value) || a.daily_cap })} /></label>
        <label className="field"><span>Minimum match</span>
          <select aria-label="Minimum match" value={a.min_match} onChange={(e) => save({ min_match: Number(e.target.value) })}>
            {[0.5, 0.6, 0.7, 0.8, 0.9].map((v) => <option key={v} value={v}>{Math.round(v * 100)}%</option>)}
          </select></label>
        <label className="field"><span>Run every</span>
          <select aria-label="Run every" value={a.interval_minutes} onChange={(e) => save({ interval_minutes: Number(e.target.value) })}>
            {[30, 60, 120, 240, 720, 1440].map((v) => <option key={v} value={v}>{v < 60 ? `${v} minutes` : `${v / 60} hour${v > 60 ? "s" : ""}`}</option>)}
          </select></label>
        <label className="field"><span>Resume profile</span>
          <select aria-label="Autopilot profile" value={a.profile || ""} onChange={(e) => save({ profile: e.target.value || null })}>
            <option value="">Default profile</option>
            {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select></label>
      </div>
      <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
        <button className="btn" onClick={runNow} disabled={a.running}>{a.running ? <><span className="spinner" />Running…</> : "Run a cycle now"}</button>
        <span className="sub2">{a.applied_today} autofilled today</span>
        {msg && <span className="tag ok">{msg}</span>}
        {!a.thread_alive && <span className="tag warn">background loop not running; restart the web service</span>}
      </div>
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
      {a.last_run && (
        <details style={{ marginTop: 10 }}>
          <summary className="sub2">Last run {a.last_run.finished ? new Date(a.last_run.finished).toLocaleString() : "(in progress)"}{a.last_run.skipped ? ` · ${a.last_run.skipped}` : ""}</summary>
          <ul className="ev">{a.last_run.log.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

const REDIRECT = typeof window === "undefined" ? "http://localhost:3000/api/google/callback" : `${window.location.origin}/api/google/callback`;

// Gmail through Google sign-in: the recommended way to connect the inbox.
export function GoogleCard() {
  const [g, setG] = useState<Google | null>(null);
  const [id, setId] = useState("");
  const [secret, setSecret] = useState("");
  const [allowSend, setAllowSend] = useState(false);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");

  const load = () => getJSON<{ google: Google }>("/api/settings").then((s) => { setG(s.google); setAllowSend(s.google.allow_send); });
  useEffect(() => { load().catch((e) => setErr(String(e.message || e))); }, []);
  if (!g) return null;

  async function saveClient() {
    setBusy("save"); setErr("");
    try { await putJSON("/api/settings", { google: { client_id: id, client_secret: secret } }); setId(""); setSecret(""); setEditing(false); await load(); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function connect() {
    setBusy("connect"); setErr("");
    try {
      await putJSON("/api/settings", { google: { allow_send: allowSend } });
      const r = await postJSON<{ url: string }>("/api/google/connect", { allow_send: allowSend });
      window.location.href = r.url;
    } catch (e) { setErr((e as Error).message); setBusy(""); }
  }
  async function disconnect() {
    if (!window.confirm("Disconnect Gmail? The app stops reading it, and Google's access is revoked.")) return;
    setBusy("disconnect"); setErr("");
    try { await postJSON("/api/google/disconnect", {}); await load(); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h3>Gmail (sign in with Google) {g.connected && <span className="tag ok">connected</span>}</h3>
      {g.connected ? (
        <>
          <p className="cap">
            Monitoring <b>{g.email}</b> every few minutes, read-only{g.can_send ? ", and replies you choose to send go out from it" : ""}.
            Only job mail is kept: anything that isn't about a job or one of your applications is skipped, never stored.
          </p>
          <div className="toolbar" style={{ marginBottom: 0 }}>
            {!g.can_send && (
              <label className="check"><input type="checkbox" checked={allowSend} onChange={(e) => setAllowSend(e.target.checked)} /><span>Allow replies</span></label>
            )}
            {!g.can_send && allowSend && <button className="btn" onClick={connect} disabled={!!busy}>Reconnect to allow replies</button>}
            <button className="btn" onClick={disconnect} disabled={!!busy}>{busy === "disconnect" ? "Disconnecting…" : "Disconnect"}</button>
          </div>
        </>
      ) : (
        <>
          <p className="cap">
            Sign in with the Google account your job mail goes to. The app reads it through the Gmail API (read-only), sorts it on the
            Inbox page and moves your applications forward. It keeps only job mail and never changes your mailbox.
          </p>
          {!g.has_client || editing ? (
            <>
              <details className="setup-steps">
                <summary>One-time setup: create your Google sign-in client (about 3 minutes)</summary>
                <ol>
                  <li>Open the <a className="link" href="https://console.cloud.google.com/projectcreate" target="_blank" rel="noreferrer">Google Cloud console ↗</a> and create a project.</li>
                  <li>Enable the <a className="link" href="https://console.cloud.google.com/apis/library/gmail.googleapis.com" target="_blank" rel="noreferrer">Gmail API ↗</a> for it.</li>
                  <li>Set up the <a className="link" href="https://console.cloud.google.com/auth/overview" target="_blank" rel="noreferrer">consent screen ↗</a> (Google Auth Platform): External, any app name, your email. Then on <a className="link" href="https://console.cloud.google.com/auth/audience" target="_blank" rel="noreferrer">Audience ↗</a> press <b>Publish app</b>. Left in Testing, Google blocks every account not listed as a test user ("Access blocked … has not completed the Google verification process") and expires sign-ins after 7 days. When signing in you'll see "Google hasn't verified this app": choose <i>Advanced → Go to … (unsafe)</i>; that's expected for a personal app only you use.</li>
                  <li>Under <a className="link" href="https://console.cloud.google.com/apis/credentials" target="_blank" rel="noreferrer">Credentials ↗</a>, create an <b>OAuth client ID</b> and paste its ID and secret below. Type <b>Web application</b>: add the redirect URI below under <i>Authorized redirect URIs</i>. Type <b>Desktop app</b>: nothing to add.</li>
                </ol>
              </details>
              <RedirectUri />
              <div className="field-grid" style={{ marginTop: 10 }}>
                <label className="field"><span>Client ID</span>
                  <input type="text" autoComplete="off" value={id} onChange={(e) => setId(e.target.value)} placeholder="….apps.googleusercontent.com" /></label>
                <label className="field"><span>Client secret</span>
                  <input type="password" autoComplete="off" value={secret} onChange={(e) => setSecret(e.target.value)} /></label>
              </div>
              <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
                <button className="btn primary" onClick={saveClient} disabled={!!busy || !id.trim() || !secret.trim()}>{busy === "save" ? "Saving…" : "Save client"}</button>
              </div>
            </>
          ) : (
            <>
            <RedirectUri />
            <div className="toolbar" style={{ marginBottom: 0 }}>
              <button className="btn primary" onClick={connect} disabled={!!busy}>{busy === "connect" ? "Opening Google…" : "Sign in with Google"}</button>
              <label className="check"><input type="checkbox" checked={allowSend} onChange={(e) => setAllowSend(e.target.checked)} /><span>Allow replies (adds Gmail send permission)</span></label>
              <span className="sub2">Client {g.client_id.slice(0, 12)}… saved</span>
              <button className="chip-clear" onClick={() => setEditing(true)}>Change client</button>
            </div>
            </>
          )}
        </>
      )}
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </div>
  );
}

function RedirectUri() {
  const [copied, setCopied] = useState(false);
  return (
    <p className="redirect-uri">
      <span className="sub2">Redirect URI (for a Web application client):</span>{" "}
      <code>{REDIRECT}</code>{" "}
      <button className="chip-clear" onClick={() => navigator.clipboard.writeText(REDIRECT).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); })}>
        {copied ? "Copied" : "Copy"}
      </button>
    </p>
  );
}

function InboxCard() {
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [pw, setPw] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");

  useEffect(() => { getJSON<{ inbox: Inbox }>("/api/settings").then((s) => setInbox(s.inbox)).catch((e) => setErr(String(e.message || e))); }, []);
  if (!inbox) return null;

  async function save() {
    setBusy("save"); setErr(""); setMsg("");
    try {
      const s = await putJSON<{ inbox: Inbox }>("/api/settings", { inbox: { address: inbox!.address, imap_host: inbox!.imap_host, smtp_host: inbox!.smtp_host || "", ...(pw ? { password: pw } : {}) } });
      setInbox(s.inbox); setPw(""); setMsg("Saved.");
    } catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function test() {
    setBusy("test"); setErr(""); setMsg("");
    try { const r = await postJSON<{ messages: number }>("/api/inbox/test", {}); setMsg(`Connected: ${r.messages} messages in the inbox.`); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }

  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h3>Other email (IMAP)</h3>
      <p className="cap">
        Not on Gmail? Any mailbox with IMAP works: use a separate address only for applications. The agent applies with it and reads it (over IMAP, from this machine) for
        confirmations, assessments, interview invites, rejections and verification codes, every few minutes (see the
        Inbox page). Replies you choose to send go out from it over SMTP. For Gmail: turn on 2-step verification and
        create an <a className="link" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noreferrer">app password ↗</a>.
      </p>
      <div className="field-grid">
        <label className="field"><span>Address</span>
          <input type="text" value={inbox.address} onChange={(e) => setInbox({ ...inbox, address: e.target.value })} /></label>
        <label className="field"><span>IMAP server</span>
          <input type="text" value={inbox.imap_host} onChange={(e) => setInbox({ ...inbox, imap_host: e.target.value })} /></label>
        <label className="field"><span>SMTP server (for replies)</span>
          <input type="text" placeholder={inbox.imap_host.replace(/^imap\./, "smtp.")} value={inbox.smtp_host || ""} onChange={(e) => setInbox({ ...inbox, smtp_host: e.target.value })} /></label>
        <label className="field"><span>App password {inbox.has_password && <span className="tag ok">saved</span>}</span>
          <input type="password" autoComplete="off" placeholder={inbox.has_password ? "•••••••• (leave blank to keep)" : ""} value={pw} onChange={(e) => setPw(e.target.value)} /></label>
      </div>
      <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
        <button className="btn primary" onClick={save} disabled={!!busy}>{busy === "save" ? "Saving…" : "Save inbox"}</button>
        <button className="btn" onClick={test} disabled={!!busy || !inbox.address}>{busy === "test" ? "Connecting…" : "Test connection"}</button>
        {msg && <span className="tag ok" role="status">{msg}</span>}
      </div>
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </div>
  );
}

function AtsPasswordCard() {
  const [has, setHas] = useState(false);
  const [pw, setPw] = useState(["", ""]);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  useEffect(() => { getJSON<{ has_ats_password: boolean }>("/api/settings").then((s) => setHas(s.has_ats_password)).catch(() => {}); }, []);

  async function save() {
    setErr(""); setMsg("");
    if (!pw[0] || pw[0] !== pw[1]) { setErr("Enter the same password twice."); return; }
    try { const s = await putJSON<{ has_ats_password: boolean }>("/api/settings", { ats_password: pw[0] }); setHas(s.has_ats_password); setPw(["", ""]); setMsg("Saved."); }
    catch (e) { setErr((e as Error).message); }
  }
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h3>Job-site accounts {has && <span className="tag ok">password saved</span>}</h3>
      <p className="cap">
        Workday and similar sites need an account per employer. The agent creates each one with your application inbox address and
        this password, then confirms it from the inbox. Use a password you don't use anywhere else. Some sites' terms forbid automated sign-ups.
      </p>
      <div className="field-grid">
        <label className="field"><span>{has ? "New password" : "Password"}</span>
          <input type="password" autoComplete="new-password" value={pw[0]} onChange={(e) => setPw([e.target.value, pw[1]])} /></label>
        <label className="field"><span>Confirm</span>
          <input type="password" autoComplete="new-password" value={pw[1]} onChange={(e) => setPw([pw[0], e.target.value])} /></label>
      </div>
      <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
        <button className="btn primary" onClick={save} disabled={!pw[0]}>Save password</button>
        {msg && <span className="tag ok">{msg}</span>}
      </div>
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </div>
  );
}
