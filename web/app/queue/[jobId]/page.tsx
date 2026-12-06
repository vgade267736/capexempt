"use client";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { NetworkPanel } from "../../components/NetworkPanel";
import { LiveApply, type LiveDetail } from "../../components/LiveApply";
import {
  APP_STATUS_LABEL, APP_STATUS_TAG, RUNNING_STATUSES, getJSON, patchJSON, postJSON, putJSON,
} from "../../lib";

type FormField = {
  key: string; label: string; kind: string; required: boolean; options: string[];
  value: string | null; source: string; confidence: number; needs_review: boolean;
  note: string; filled: boolean;
};
type Detail = {
  job_id: number; title: string; employer: string; ats: string | null; url: string;
  form_url: string | null; status: string; has_resume: boolean; has_screenshot: boolean;
  form: FormField[]; blockers: string[]; updated_at: string | null; submitted_at: string | null;
  log: string[];
  progress: LiveDetail["progress"]; stop_requested: boolean;
  location: string | null; employer_slug: string; domain: string | null;
  profile_id: string | null; resume_approved: boolean; cover_letter: string | null;
  has_cover_letter_pdf: boolean; description: string | null;
  tailoring: {
    edits?: string; headline?: string; summary?: string; warnings?: string[];
    bullets?: { fact_id: string; original: string; rephrased: string; generated: boolean; edited?: boolean }[];
  };
};

const SOURCE_LABEL: Record<string, string> = {
  profile: "profile", answers: "standing answer", bank: "your past answer",
  ai: "AI draft", resume: "tailored resume", you: "you", none: "unanswered",
};
const TRACKED = ["submitted", "assessment", "interview", "offer", "rejected", "closed", "withdrawn"];
const YES = ["yes", "true", "1", "checked", "agree", "i agree"];

export default function Review({ params }: { params: { jobId: string } }) {
  const id = params.jobId;
  const [d, setD] = useState<Detail | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [err, setErr] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [missing, setMissing] = useState(false);

  const load = useCallback(async () => {
    try {
      const x = await getJSON<Detail>(`/api/applications/${id}`);
      setD(x);
      setMissing(false);
      // Don't clobber the user's in-progress edits on a background poll.
      setValues((cur) => {
        const next: Record<string, string> = {};
        for (const f of x.form) next[f.key] = cur[f.key] ?? f.value ?? "";
        return next;
      });
    } catch (e) {
      if (String(e).includes("404") || String(e).includes("no application")) setMissing(true);
      else setErr(String((e as Error).message || e));
    }
  }, [id]);

  useEffect(() => { load(); }, [load]);

  const running = !!d && RUNNING_STATUSES.includes(d.status);
  useEffect(() => {
    if (!running) return;
    // Fast enough that answers appear as they go in.
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [running, load]);

  const unfilledRequired = useMemo(
    () => (d?.form || []).filter((f) => f.required && f.kind !== "file" && !(values[f.key] || "").trim()),
    [d, values],
  );
  const flagged = (d?.form || []).filter((f) => f.needs_review).length;

  async function runAutofill() {
    setErr("");
    try {
      await postJSON(`/api/autofill/${id}`, {});
      setValues({});
      await load();
    } catch (e) { setErr((e as Error).message); }
  }

  async function submit() {
    setErr(""); setConfirming(false);
    const send: Record<string, string | null> = {};
    for (const f of d?.form || []) if (f.kind !== "file") send[f.key] = values[f.key]?.trim() ? values[f.key] : null;
    try {
      await postJSON(`/api/autofill/${id}/submit`, { values: send });
      await load();
    } catch (e) { setErr((e as Error).message); }
  }

  async function setStatus(status: string) {
    try { await patchJSON(`/api/applications/${id}`, { status }); await load(); }
    catch (e) { setErr((e as Error).message); }
  }

  if (missing) {
    return (
      <div className="card"><div className="empty">
        Nothing has been prepared for this job yet.{" "}
        <button className="btn primary" onClick={runAutofill}>Autofill application</button>
      </div></div>
    );
  }
  if (!d) return <div className="loading">{err || "Loading…"}</div>;
  // While the agent works, show it working; review comes after.
  if (running) return <LiveApply d={d} onChange={load} />;

  const done = ["submitted", "assessment", "interview", "offer", "rejected", "withdrawn", "closed"].includes(d.status);

  return (
    <>
      <div className="head">
        <div>
          <p className="sub2"><Link href="/queue">← Applications</Link></p>
          <h1>{d.title}</h1>
          <p>
            {d.employer}{d.ats ? ` · ${d.ats}` : ""} ·{" "}
            <span className={`tag ${APP_STATUS_TAG[d.status] || ""}`}>{APP_STATUS_LABEL[d.status] || d.status}</span>
            {running && <span className="spinner" aria-label="working" style={{ marginLeft: 8 }} />}
          </p>
        </div>
        <div className="toolbar">
          <a className="btn" href={d.url} target="_blank" rel="noreferrer">Posting ↗</a>
          {d.has_resume && <a className="btn" href={`/resume/${d.job_id}`} target="_blank" rel="noreferrer">Resume PDF ↗</a>}
          <label className="sr-only" htmlFor="track">Application status</label>
          <select id="track" aria-label="Application status" value={TRACKED.includes(d.status) ? d.status : ""} onChange={(e) => e.target.value && setStatus(e.target.value)}>
            <option value="">Track status…</option>
            {TRACKED.map((s) => <option key={s} value={s}>{APP_STATUS_LABEL[s]}</option>)}
          </select>
        </div>
      </div>

      {err && <div className="banner" role="alert">{err}</div>}
      {d.status === "stopped" ? (
        <div className="card stopped-card" role="status">
          <h3>You stopped this application</h3>
          <p className="cap">Nothing was submitted. {(d.progress?.fields || []).length
            ? `It had filled ${(d.progress.fields || []).length} answer${(d.progress.fields || []).length === 1 ? "" : "s"} before stopping:` : ""}</p>
          {(d.progress?.fields || []).length > 0 && (
            <ul className="ev">{(d.progress.fields || []).map((f, i) => <li key={i}><b>{f.label}</b>: {f.value || "—"}</li>)}</ul>
          )}
          <div className="toolbar" style={{ marginTop: 10, marginBottom: 0 }}>
            <button className="btn primary" onClick={runAutofill}>Start again</button>
            <a className="btn" href={d.form_url || d.url} target="_blank" rel="noreferrer">Apply on the site ↗</a>
          </div>
        </div>
      ) : d.blockers.map((b) => (
        <div key={b} className="banner" role="status">
          {b} Your answers are saved below. Open the <a href={d.form_url || d.url} target="_blank" rel="noreferrer">application ↗</a> and finish it by hand.
        </div>
      ))}

      {(d.tailoring?.bullets?.length || 0) > 0 && (
        <ResumePanel d={d} onSaved={load} disabled={running || done} />
      )}
      {d.cover_letter && <CoverPanel d={d} onSaved={load} disabled={running || done} />}
      <details className="card" style={{ marginBottom: 14 }}>
        <summary className="panel-sum"><h3 style={{ display: "inline" }}>Networking</h3> <span className="sub2">recruiters, hiring manager, alumni, and drafted messages</span></summary>
        <NetworkPanel jobId={d.job_id} profile={d.profile_id || undefined} />
      </details>

      {d.form.length === 0 && d.status === "resume_review" ? null : d.form.length === 0 ? (
        <div className="card"><div className="empty">
          {running ? "The agent is opening the application form…" : (
            <>The form hasn't been filled yet. <button className="btn primary" onClick={runAutofill}>Autofill application</button></>
          )}
        </div></div>
      ) : (
        <div className="cards-2" style={{ alignItems: "start" }}>
          <div className="card">
            <h3>Answers ({d.form.length} fields{flagged ? `, ${flagged} flagged` : ""})</h3>
            <p className="cap">Check every answer before you submit. Anything you change is saved as your answer for the next form that asks the same question.</p>
            <div>
              {d.form.map((f) => (
                <FieldRow key={f.key} f={f} value={values[f.key] ?? ""} disabled={running || done}
                  onChange={(v) => setValues((cur) => ({ ...cur, [f.key]: v }))} />
              ))}
            </div>
            <div className="toolbar" style={{ marginTop: 12 }}>
              {!done && (confirming ? (
                <>
                  <button className="btn primary" onClick={submit} disabled={running}>Confirm: send to {d.employer}</button>
                  <button className="btn" onClick={() => setConfirming(false)}>Cancel</button>
                </>
              ) : (
                <button className="btn primary" onClick={() => setConfirming(true)} disabled={running || unfilledRequired.length > 0}>
                  Submit application
                </button>
              ))}
              {!done && <button className="btn" onClick={runAutofill} disabled={running}>Re-run autofill</button>}
              {unfilledRequired.length > 0 && !done && (
                <span className="tag warn">{unfilledRequired.length} required field(s) empty</span>
              )}
            </div>
          </div>

          <div className="card">
            <h3>What the employer will see</h3>
            <p className="cap">A screenshot of the filled form, taken by the agent{d.updated_at ? ` at ${new Date(d.updated_at).toLocaleString()}` : ""}.</p>
            {d.has_screenshot ? (
              <div className="shot-wrap">
                <img className="shot" alt={`Filled application form for ${d.title}`} src={`/api/applications/${d.job_id}/screenshot?t=${encodeURIComponent(d.updated_at || "")}`} />
              </div>
            ) : <div className="empty">No screenshot yet.</div>}
            <details style={{ marginTop: 12 }}>
              <summary className="sub2">Activity log ({d.log.length})</summary>
              <ol className="sub2" style={{ marginTop: 6 }}>{d.log.map((l, i) => <li key={i}>{l}</li>)}</ol>
            </details>
          </div>
        </div>
      )}
    </>
  );
}

// Word-level diff (LCS) so a reviewer sees exactly what tailoring changed.
function wordDiff(a: string, b: string): { t: string; k: "same" | "add" | "del" }[] {
  const x = a.split(/(\s+)/), y = b.split(/(\s+)/);
  const n = x.length, m = y.length;
  const L: number[][] = Array.from({ length: n + 1 }, () => new Array(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out: { t: string; k: "same" | "add" | "del" }[] = [];
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { out.push({ t: x[i], k: "same" }); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) { out.push({ t: x[i], k: "del" }); i++; }
    else { out.push({ t: y[j], k: "add" }); j++; }
  }
  while (i < n) out.push({ t: x[i++], k: "del" });
  while (j < m) out.push({ t: y[j++], k: "add" });
  return out;
}

function ResumePanel({ d, onSaved, disabled }: { d: Detail; onSaved: () => void; disabled: boolean }) {
  const t = d.tailoring;
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [removed, setRemoved] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const waiting = d.status === "resume_review";
  const changed = (t.bullets || []).filter((b) => b.original !== b.rephrased).length;

  async function save(approve: boolean) {
    setBusy(true); setErr("");
    const bullets = (t.bullets || []).flatMap((b) =>
      removed[b.fact_id] ? [{ fact_id: b.fact_id, remove: true }]
        : edits[b.fact_id] !== undefined && edits[b.fact_id] !== b.rephrased ? [{ fact_id: b.fact_id, rephrased: edits[b.fact_id] }] : []);
    try {
      await putJSON(`/api/applications/${d.job_id}/resume`, { bullets, approve });
      setEdits({}); setRemoved({}); onSaved();
    } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }
  const dirty = Object.keys(edits).length > 0 || Object.keys(removed).length > 0;

  return (
    <details className="card" style={{ marginBottom: 14 }} open={waiting}>
      <summary className="panel-sum">
        <h3 style={{ display: "inline" }}>Resume changes</h3>{" "}
        <span className="sub2">{t.edits === "none" ? "sent as written" : `${changed} of ${(t.bullets || []).length} bullets reworded (${t.edits || "honest"})`}</span>
        {waiting && <span className="tag warn" style={{ marginLeft: 8 }}>Needs your approval</span>}
      </summary>
      {err && <div className="banner" role="alert">{err}</div>}
      {(t.warnings || []).length > 0 && <ul className="ev">{(t.warnings || []).map((w, i) => <li key={i}>{w}</li>)}</ul>}
      <div className="diff-list">
        {(t.bullets || []).map((b) => (
          <div key={b.fact_id} className={`diff-row${removed[b.fact_id] ? " removed" : ""}`}>
            <div className="diff-text">
              {b.generated && <span className="tag warn" style={{ marginRight: 6 }}>unverified: not in your resume</span>}
              {b.edited && <span className="tag cat" style={{ marginRight: 6 }}>edited</span>}
              {wordDiff(b.original || "", b.rephrased).map((w, i) =>
                w.k === "same" ? <span key={i}>{w.t}</span>
                  : w.k === "add" ? <ins key={i}>{w.t}</ins> : <del key={i}>{w.t}</del>)}
            </div>
            {!disabled && (
              <div className="diff-edit">
                <textarea aria-label="Edit bullet" rows={2} value={edits[b.fact_id] ?? b.rephrased}
                  onChange={(e) => setEdits({ ...edits, [b.fact_id]: e.target.value })} />
                <button type="button" className="linkish" onClick={() => setRemoved({ ...removed, [b.fact_id]: !removed[b.fact_id] })}>
                  {removed[b.fact_id] ? "Keep" : "Remove"}
                </button>
              </div>
            )}
          </div>
        ))}
      </div>
      {!disabled && (
        <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
          {waiting && <button className="btn primary" disabled={busy} onClick={() => save(true)}>{busy ? "Saving…" : dirty ? "Save edits and continue" : "Approve and continue"}</button>}
          {!waiting && dirty && <button className="btn primary" disabled={busy} onClick={() => save(false)}>{busy ? "Saving…" : "Save and re-render PDF"}</button>}
          <a className="btn" href={`/resume/${d.job_id}`} target="_blank" rel="noreferrer">Resume PDF ↗</a>
        </div>
      )}
      {d.description && (
        <details style={{ marginTop: 12 }}>
          <summary className="sub2">Job description, as posted when you applied</summary>
          <pre className="jd">{d.description}</pre>
        </details>
      )}
    </details>
  );
}

function CoverPanel({ d, onSaved, disabled }: { d: Detail; onSaved: () => void; disabled: boolean }) {
  const [text, setText] = useState(d.cover_letter || "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  async function save() {
    setBusy(true); setErr("");
    try { await putJSON(`/api/applications/${d.job_id}/cover_letter`, { text }); onSaved(); }
    catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }
  return (
    <details className="card" style={{ marginBottom: 14 }}>
      <summary className="panel-sum"><h3 style={{ display: "inline" }}>Cover letter</h3> <span className="sub2">{(d.cover_letter || "").split(/\s+/).length} words, written from your resume</span></summary>
      {err && <div className="banner" role="alert">{err}</div>}
      <textarea aria-label="Cover letter" rows={12} value={text} disabled={disabled} onChange={(e) => setText(e.target.value)} style={{ marginTop: 10 }} />
      <div className="toolbar" style={{ marginTop: 10, marginBottom: 0 }}>
        {!disabled && <button className="btn primary" disabled={busy || text === d.cover_letter} onClick={save}>{busy ? "Saving…" : "Save cover letter"}</button>}
        {d.has_cover_letter_pdf && <a className="btn" href={`/api/applications/${d.job_id}/cover_letter.pdf`} target="_blank" rel="noreferrer">PDF ↗</a>}
      </div>
    </details>
  );
}

function FieldRow({ f, value, onChange, disabled }: {
  f: FormField; value: string; onChange: (v: string) => void; disabled: boolean;
}) {
  const inputId = `f-${f.key}`;
  let control;
  if (f.kind === "file") {
    control = <span className="sub2">{f.value ? "Tailored resume PDF" : "Attach in the ATS yourself"}</span>;
  } else if (f.kind === "checkbox" && f.options.length === 0) {
    control = (
      <label className="check">
        <input id={inputId} type="checkbox" disabled={disabled} checked={YES.includes(value.trim().toLowerCase())}
          onChange={(e) => onChange(e.target.checked ? "Yes" : "")} />
        <span>Check this box</span>
      </label>
    );
  } else if (f.options.length > 0) {
    control = (
      <select id={inputId} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
        <option value="">— choose —</option>
        {value && !f.options.includes(value) && <option value={value}>{value}</option>}
        {f.options.map((o, i) => <option key={`${o}-${i}`} value={o}>{o}</option>)}
      </select>
    );
  } else if (f.kind === "textarea" || value.length > 80) {
    control = <textarea id={inputId} rows={Math.min(10, Math.max(3, Math.ceil(value.length / 70)))} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} />;
  } else {
    control = <input id={inputId} type="text" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <div className={`qa${f.needs_review ? " flag" : ""}`}>
      <div className="qa-head">
        <label className="qa-label" htmlFor={inputId}>{f.label || f.key}{f.required ? " *" : ""}</label>
        <span className={`tag ${f.source === "ai" ? "cat" : f.source === "none" ? "warn" : "ok"}`}>{SOURCE_LABEL[f.source] || f.source}</span>
        {f.source === "ai" && <span className="qa-note">{Math.round(f.confidence * 100)}% confident</span>}
        {f.needs_review && <span className="tag warn">check this</span>}
      </div>
      {control}
      {f.note && <div className="qa-note">{f.note}</div>}
    </div>
  );
}
