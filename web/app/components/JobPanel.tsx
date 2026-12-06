"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { APP_STATUS_LABEL, RUNNING_STATUSES, getJSON, postJSON } from "../lib";
import { WorkAuth } from "./WorkAuth";

type Block = { t: "h" | "p" | "li"; text: string };
type Detail = {
  id: number; title: string; url: string; location: string | null; remote: boolean;
  posted_on: string | null; posted_at: string | null; pay: string | null; level: string; tags: string[];
  relevance: number; described: boolean; blocks: Block[];
  facts: { experience?: string; degree?: string; field?: string; type?: string; workplace?: string };
  signals: string[]; excludes_you: string[]; hidden: boolean; saved: boolean;
  app_status: string | null; autofill: boolean;
  employer: { name: string; slug: string; domain: string | null; ats: string | null; city: string | null; state: string | null;
    lca: number | null; median_wage: number | null; cap_exempt: boolean; category: string; clearance: boolean; hidden: boolean };
};

const LEVEL: Record<string, string> = { intern: "Internship", entry: "Entry level", mid: "Mid level", senior: "Senior", staff: "Staff+", manager: "Manager" };

function posted(d: Detail): string {
  if (!d.posted_at) return (d.posted_on || "").replace("Posted ", "");
  const days = Math.floor((Date.now() - new Date(d.posted_at).getTime()) / 86_400_000);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : days < 30 ? `${days} days ago` : new Date(d.posted_at).toLocaleDateString();
}

// The job's details in a side panel: what a reader checks before deciding
// (where, pay, level, requirements, work authorization) and the full
// description, with the actions beside it. Opened from a card; Esc or the ×
// closes it and returns focus to where it was.
export function JobPanel({ jobId, onClose, onApply, onChanged }: {
  jobId: number; onClose: () => void; onApply: (id: number) => void; onChanged: () => void;
}) {
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const closeRef = useRef<HTMLButtonElement>(null);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    setD(null); setErr("");
    getJSON<Detail>(`/api/jobs/${jobId}`).then(setD).catch((e) => setErr(String(e.message || e)));
  }, [jobId]);

  useEffect(() => {
    opener.current = document.activeElement;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      (opener.current as HTMLElement | null)?.focus?.();
    };
  }, [onClose]);

  async function act(name: string, fn: () => Promise<unknown>) {
    setBusy(name); setErr("");
    try { await fn(); } catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  const readDescription = () => act("read", async () => setD(await postJSON<Detail>(`/api/jobs/${jobId}/describe`, {})));
  const toggleSave = () => act("save", async () => {
    await postJSON(`/api/jobs/${jobId}/save`, { saved: !d!.saved });
    setD({ ...d!, saved: !d!.saved }); onChanged();
  });
  const notInterested = () => act("pass", async () => {
    await postJSON(`/api/jobs/${jobId}/pass`, { hidden: !d!.hidden });
    setD({ ...d!, hidden: !d!.hidden }); onChanged();
  });
  const hideCompany = () => act("hide", async () => {
    const hide = !d!.employer.hidden;
    if (hide && !window.confirm(`Hide every job from ${d!.employer.name}? You can show them again from this panel or the company page.`)) return;
    await postJSON(`/api/employers/${d!.employer.slug}/hide`, { hidden: hide });
    setD({ ...d!, employer: { ...d!.employer, hidden: hide } }); onChanged();
  });

  const f = d?.facts || {};
  const where = d ? (d.remote && !(d.location || "").toLowerCase().includes("remote") ? `${d.location || "Remote"} · Remote` : d.location) : null;
  const facts: [string, string | null | undefined][] = d ? [
    ["Location", where], ["Pay", d.pay], ["Workplace", f.workplace], ["Type", f.type],
    ["Level", LEVEL[d.level] || d.level], ["Experience", f.experience], ["Posted", posted(d)],
  ] : [];

  return (
    <>
      <div className="panel-backdrop" onClick={onClose} aria-hidden="true" />
      <aside className="job-panel" role="dialog" aria-modal="true" aria-labelledby="job-panel-title">
        <div className="job-panel-head">
          <div>
            <h2 id="job-panel-title">{d ? d.title : err ? "Couldn't load this job" : "Loading…"}</h2>
            {d && (
              <p className="job-panel-co">
                <Link className="link" href={`/company/${d.employer.slug}`}>{d.employer.name}</Link>
                {d.employer.domain && <> · <a className="linkish" href={`https://${d.employer.domain}`} target="_blank" rel="noreferrer">{d.employer.domain} ↗</a></>}
              </p>
            )}
          </div>
          <button ref={closeRef} className="panel-close" onClick={onClose} aria-label="Close job details">×</button>
        </div>

        {err && <div className="banner" role="alert" style={{ margin: "0 24px 12px" }}>{err}</div>}

        {d && (
          <div className="job-panel-body">
            <dl className="job-facts">
              {facts.filter(([, v]) => v).map(([k, v]) => (
                <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
              ))}
            </dl>

            <WorkAuth signals={d.signals} excludesYou={d.excludes_you} lca={d.employer.lca} capExempt={d.employer.cap_exempt} clearanceLab={d.employer.clearance} />
            <div className="job-tags" style={{ marginBottom: 6 }}>
              {d.employer.ats && <span className="tag">via {d.employer.ats}</span>}
              {[d.employer.city, d.employer.state].filter(Boolean).length > 0 && <span className="tag">HQ {[d.employer.city, d.employer.state].filter(Boolean).join(", ")}</span>}
              {d.employer.median_wage ? <span className="tag" title="Median annual wage on its H-1B filings">H-1B median ${d.employer.median_wage.toLocaleString()}</span> : null}
              {d.tags.map((t) => <span className="tag" key={t}>{t}</span>)}
            </div>

            {(f.degree || f.field || f.experience) && (
              <section className="panel-sec">
                <h3>Requirements</h3>
                <dl className="job-facts two">
                  {f.experience && <div><dt>Experience</dt><dd>{f.experience}</dd></div>}
                  {f.degree && <div><dt>Education</dt><dd>{f.degree}</dd></div>}
                  {f.field && <div><dt>Field of study</dt><dd>{f.field}</dd></div>}
                </dl>
                <p className="sub2" style={{ margin: "6px 0 0" }}>Read from the posting by pattern; check the description below.</p>
              </section>
            )}

            <section className="panel-sec">
              <h3>Job description</h3>
              {d.described ? (
                <div className="jd">
                  {d.blocks.map((b, i) => b.t === "h"
                    ? <h4 key={i}>{b.text}</h4>
                    : b.t === "li" ? <p key={i} className="jd-li">{b.text}</p> : <p key={i}>{b.text}</p>)}
                </div>
              ) : (
                <div className="sub2">
                  jobsmith listed this posting but hasn&apos;t read its description yet.{" "}
                  <button className="btn small" onClick={readDescription} disabled={!!busy}>{busy === "read" ? <><span className="spinner" />Reading…</> : "Read it now"}</button>
                </div>
              )}
            </section>
          </div>
        )}

        {d && (
          <div className="job-panel-foot">
            <div className="panel-links">
              <a className="linkish" href={d.url} target="_blank" rel="noreferrer">View original posting ↗</a>
              <button className="chip-clear" onClick={notInterested} disabled={!!busy}>{d.hidden ? "Show in feed again" : "Not interested"}</button>
              <button className="chip-clear" onClick={hideCompany} disabled={!!busy}>{d.employer.hidden ? `Show ${d.employer.name}` : `Hide ${d.employer.name}`}</button>
            </div>
            <div className="panel-actions">
              <button className={`btn${d.saved ? " on" : ""}`} onClick={toggleSave} disabled={!!busy} aria-pressed={d.saved}>{d.saved ? "★ Saved" : "☆ Save"}</button>
              {d.app_status ? (
                <Link className="btn primary" href={`/queue/${d.id}`}>
                  {RUNNING_STATUSES.includes(d.app_status) && <span className="spinner" />}{APP_STATUS_LABEL[d.app_status] || d.app_status}
                </Link>
              ) : d.excludes_you.length ? (
                <a className="btn" href={d.url} target="_blank" rel="noreferrer"
                  title="This posting's stated restrictions rule you out, based on your work-authorization answers, so the agent won't apply.">Rules you out ↗</a>
              ) : !d.autofill ? (
                <a className="btn primary" href={d.url} target="_blank" rel="noreferrer">Apply on site ↗</a>
              ) : (
                <button className="btn primary" onClick={() => { onApply(d.id); onClose(); }}>Apply now</button>
              )}
            </div>
          </div>
        )}
      </aside>
    </>
  );
}
