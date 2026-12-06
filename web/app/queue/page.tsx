"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { APP_STATUS_LABEL, APP_STATUS_TAG, RUNNING_STATUSES, getJSON, patchJSON, postJSON } from "../lib";

type App = {
  job_id: number; title: string; employer: string; status: string;
  url: string; has_resume: boolean; has_form: boolean; needs_review: number;
  updated_at: string | null; submitted_at: string | null; log: string[];
};
type Mail = { id: number; subject: string; sender: string; kind: string; received_at: string | null; job_id: number | null; job: string | null; employer: string | null };

// The pipeline: where an application is between "the agent is on it" and done.
const COLUMNS: { key: string; label: string; statuses: string[] }[] = [
  { key: "progress", label: "In progress", statuses: ["queued", "tailoring", "tailored", "resume_review", "filling", "filled", "needs_user", "submitting", "error", "stopped"] },
  { key: "applied", label: "Applied", statuses: ["submitted"] },
  { key: "assessment", label: "Assessment", statuses: ["assessment"] },
  { key: "interview", label: "Interview", statuses: ["interview"] },
  { key: "offer", label: "Offer", statuses: ["offer"] },
  { key: "closed", label: "Closed", statuses: ["rejected", "closed", "withdrawn"] },
];
const MOVE_TO = ["submitted", "assessment", "interview", "offer", "rejected", "closed", "withdrawn"];
const KIND_TAG: Record<string, string> = { offer: "ok", interview: "ok", assessment: "cat", confirmation: "", rejection: "warn", closed: "", verification: "cat", other: "" };

export default function Tracker() {
  const [apps, setApps] = useState<App[]>([]);
  const [mail, setMail] = useState<Mail[]>([]);
  const [view, setView] = useState<"board" | "list">("board");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [syncMsg, setSyncMsg] = useState("");
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(() => Promise.all([
    getJSON<App[]>("/api/applications").then(setApps),
    getJSON<{ messages: Mail[] }>("/api/inbox?limit=12").then((d) => setMail(d.messages)),
  ]).then(() => setLoading(false)), []);
  useEffect(() => { load().catch((e) => setErr(String(e.message || e))); }, [load]);

  const anyRunning = apps.some((a) => RUNNING_STATUSES.includes(a.status));
  useEffect(() => {
    if (!anyRunning) return;
    const t = setInterval(load, 3000);
    return () => clearInterval(t);
  }, [anyRunning, load]);

  async function move(jobId: number, status: string) {
    setErr("");
    try { await patchJSON(`/api/applications/${jobId}`, { status }); await load(); }
    catch (e) { setErr((e as Error).message); }
  }
  async function autofill(jobId: number) {
    setErr("");
    try { await postJSON(`/api/autofill/${jobId}`, {}); await load(); }
    catch (e) { setErr((e as Error).message); }
  }
  async function sync() {
    setSyncing(true); setSyncMsg(""); setErr("");
    try {
      const r = await postJSON<{ fetched: number; new: number; updated: unknown[] }>("/api/inbox/sync", {});
      setSyncMsg(`Read ${r.fetched} emails: ${r.new} new, ${r.updated.length} tracker updates.`);
      await load();
    } catch (e) { setErr((e as Error).message); }
    setSyncing(false);
  }

  const counts = Object.fromEntries(COLUMNS.map((c) => [c.key, apps.filter((a) => c.statuses.includes(a.status)).length]));

  return (
    <>
      <div className="head">
        <div>
          <h1>Applications</h1>
          <p>Everything you've applied to, from the agent filling the form to an offer. Emails in your application inbox move cards forward on their own.</p>
        </div>
        <div className="seg small" role="radiogroup" aria-label="View">
          <button type="button" role="radio" aria-checked={view === "board"} className={view === "board" ? "on" : ""} onClick={() => setView("board")}>Board</button>
          <button type="button" role="radio" aria-checked={view === "list"} className={view === "list" ? "on" : ""} onClick={() => setView("list")}>List</button>
        </div>
      </div>

      {err && <div className="banner" role="alert">{err}</div>}

      <div className="pipeline-sum" aria-label="Pipeline summary">
        {COLUMNS.map((c) => <span key={c.key}><b>{counts[c.key]}</b> {c.label}</span>)}
      </div>

      {loading ? <div className="loading">Loading…</div> : apps.length === 0 ? (
        <div className="card"><div className="empty">
          Nothing yet. Pick jobs on the <Link className="link" href="/jobs">Jobs</Link> page and hit <b>Apply now</b>.
        </div></div>
      ) : view === "board" ? (
        <div className="board">
          {COLUMNS.map((c) => (
            <section key={c.key} className="board-col" aria-label={c.label}>
              <h2 className="board-h">{c.label} <span className="sub2">{counts[c.key]}</span></h2>
              {apps.filter((a) => c.statuses.includes(a.status)).map((a) => (
                <article key={a.job_id} className="board-card">
                  <Link href={`/queue/${a.job_id}`} className="board-title">{a.title}</Link>
                  <div className="sub2">{a.employer}</div>
                  <div className="board-meta">
                    <span className={`tag ${APP_STATUS_TAG[a.status] || ""}`}>
                      {RUNNING_STATUSES.includes(a.status) && <span className="spinner" />}
                      {a.status === "filled" ? "Ready to review" : APP_STATUS_LABEL[a.status] || a.status}
                    </span>
                    {a.needs_review > 0 && a.status === "filled" && <span className="sub2">{a.needs_review} to check</span>}
                  </div>
                  <div className="board-actions">
                    {c.key === "progress" && !a.has_form && !RUNNING_STATUSES.includes(a.status) && a.status !== "resume_review"
                      ? <button className="btn small primary" onClick={() => autofill(a.job_id)}>Autofill</button>
                      : <Link className="btn small" href={`/queue/${a.job_id}`}>{a.status === "resume_review" ? "Approve resume" : "Open"}</Link>}
                    <label className="sr-only" htmlFor={`mv-${a.job_id}`}>Move {a.title}</label>
                    <select id={`mv-${a.job_id}`} className="board-move" value="" onChange={(e) => e.target.value && move(a.job_id, e.target.value)}>
                      <option value="">Move to…</option>
                      {MOVE_TO.filter((s) => s !== a.status).map((s) => <option key={s} value={s}>{APP_STATUS_LABEL[s]}</option>)}
                    </select>
                  </div>
                </article>
              ))}
            </section>
          ))}
        </div>
      ) : (
        <div className="card" style={{ padding: 0 }}>
          <table>
            <thead><tr><th>Job</th><th>Employer</th><th>Status</th><th>Updated</th><th><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {apps.map((a) => (
                <tr key={a.job_id}>
                  <td><Link href={`/queue/${a.job_id}`} style={{ fontWeight: 550 }}>{a.title}</Link></td>
                  <td className="sub2">{a.employer}</td>
                  <td><span className={`tag ${APP_STATUS_TAG[a.status] || ""}`}>{APP_STATUS_LABEL[a.status] || a.status}</span></td>
                  <td className="sub2">{a.updated_at ? new Date(a.updated_at).toLocaleDateString() : "—"}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    {a.has_resume && <a className="btn small" href={`/resume/${a.job_id}`} target="_blank" rel="noreferrer">PDF ↗</a>}{" "}
                    <a className="btn small" href={a.url} target="_blank" rel="noreferrer">Posting ↗</a>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card" style={{ marginTop: 18 }}>
        <div className="toolbar" style={{ marginBottom: 8 }}>
          <h3 style={{ margin: 0 }}>Application inbox</h3>
          <button className="btn small" onClick={sync} disabled={syncing}>{syncing ? <><span className="spinner" />Reading…</> : "Check for new email"}</button>
          {syncMsg && <span className="sub2" role="status">{syncMsg}</span>}
          <Link className="linkish" href="/inbox" style={{ marginLeft: "auto" }}>Open inbox →</Link>
        </div>
        {mail.length === 0 ? (
          <p className="sub2">No application email yet. Set up your dedicated inbox in Settings; confirmations, assessments, interview invites and rejections then show up here and update the board.</p>
        ) : (
          <ul className="mail-list">
            {mail.map((m) => (
              <li key={m.id}>
                <span className={`tag ${KIND_TAG[m.kind] || ""}`}>{m.kind}</span>
                <Link className="mail-subj" href={`/inbox?m=${m.id}`}>{m.subject}</Link>
                <span className="sub2">{m.job ? `${m.job} · ${m.employer}` : "not matched to an application"}</span>
                <span className="sub2">{m.received_at ? new Date(m.received_at).toLocaleDateString() : ""}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </>
  );
}
