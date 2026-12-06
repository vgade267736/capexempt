"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { postJSON } from "../lib";
import { Avatar } from "./Avatar";

type FieldProgress = { label: string; value: string; source: string; filled: boolean; needs_review: boolean; note: string };
export type LiveDetail = {
  job_id: number; title: string; employer: string; employer_slug: string; location: string | null;
  url: string; status: string; stop_requested: boolean;
  progress: { phase?: string; fields?: FieldProgress[]; started_at?: string };
};

// What the agent is doing, in words a person would use.
function phaseText(phase: string | undefined, status: string): [string, string] {
  if (status === "submitting" && (!phase || phase === "starting")) return ["Getting ready to submit", "Re-opening the form with the answers you approved."];
  switch (true) {
    case phase === "tailoring": return ["Tailoring your resume", "Rewording your resume for this role from your own facts."];
    case phase === "opening": return ["Opening the application", "Loading the employer's application form."];
    case phase === "reading": return ["Reading the form", "Finding every question the form asks."];
    case phase === "answering": return ["Drafting your answers", "From your profile, your standing answers and what you've answered before."];
    case phase === "filling": return ["Filling in your answers", "Each answer appears on the right as it goes in."];
    case phase === "submitting": return ["Submitting", "Sending the application."];
    case !!phase && phase.startsWith("Workday: "): return [`Workday: ${phase!.slice(9)}`, "Workday asks in steps; filling this one."];
    default: return ["Starting", "Getting the application ready."];
  }
}

const REUSED = new Set(["bank", "answers"]);

// The application while the agent works on it: what it's doing now, each
// question and answer as it's filled, and a way to stop it. Stopping is checked
// before every field and before submitting, so nothing is sent after it.
export function LiveApply({ d, onChange }: { d: LiveDetail; onChange: () => void }) {
  const [stopping, setStopping] = useState(false);
  const [err, setErr] = useState("");
  const listEnd = useRef<HTMLDivElement>(null);
  const fields = d.progress.fields || [];
  const reused = fields.filter((f) => REUSED.has(f.source)).length;
  const [title, sub] = phaseText(d.progress.phase, d.status);

  // Follow the newest answer, unless the user has scrolled up to read.
  const count = fields.length;
  useEffect(() => {
    const el = listEnd.current?.parentElement;
    if (!el) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 160) listEnd.current?.scrollIntoView({ block: "end" });
  }, [count]);

  async function stop() {
    setStopping(true); setErr("");
    try { await postJSON(`/api/applications/${d.job_id}/stop`, {}); onChange(); }
    catch (e) { setErr((e as Error).message); setStopping(false); }
  }

  const stopRequested = stopping || d.stop_requested;
  return (
    <div className="live-apply">
      <header className="live-head">
        <Link href="/queue" className="live-back" aria-label="Back to applications">←</Link>
        <Avatar name={d.employer} size={52} />
        <div className="live-title">
          <h1>
            <Link href={`/company/${d.employer_slug}`}>{d.employer}</Link>{" "}
            <a className="linkish" href={d.url} target="_blank" rel="noreferrer" aria-label="Open the posting">↗</a>
          </h1>
          <p>{d.title}{d.location ? ` · ${d.location}` : ""}</p>
        </div>
        <span className="live-pill" role="status">
          <span className="status-dot on" />{stopRequested ? "Stopping…" : d.status === "submitting" ? "Submitting" : "Applying"}
        </span>
      </header>

      <div className="live-cols">
        <section className="live-now" aria-label="What the agent is doing">
          <p className="eyebrow">Applying now</p>
          <h2>{stopRequested ? "Stopping before the next answer" : `Filling the ${d.employer} application`}</h2>
          <p className="live-phase"><span className="spinner" />{stopRequested ? "Nothing will be submitted." : title}</p>
          {!stopRequested && <p className="sub2">{sub}</p>}
          <p className="sub2" style={{ marginTop: 18 }}>You can leave this page. The application keeps going, and the Applications page shows when it&apos;s done.</p>
          {err && <div className="banner" role="alert" style={{ marginTop: 12 }}>{err}</div>}
        </section>

        <section className="live-filling" aria-label="What I'm filling" aria-live="polite">
          <p className="eyebrow">What I&apos;m filling</p>
          <p className="sub2" style={{ margin: "0 0 12px" }}>
            {fields.length === 0 ? "Answers appear here as they go into the form."
              : `${fields.length} answer${fields.length === 1 ? "" : "s"} so far${reused ? ` · ${reused} reused from your earlier answers` : ""}`}
          </p>
          <ol className="live-list">
            {fields.map((f, i) => {
              const mark = !f.filled ? "✕" : f.needs_review ? "!" : "✓";
              const cls = !f.filled ? "bad" : f.needs_review ? "review" : "ok";
              return (
                <li key={i} className={cls}>
                  <span className="live-mark" aria-label={!f.filled ? "couldn't fill" : f.needs_review ? "needs your review" : "filled"}>{mark}</span>
                  <div>
                    <p className="live-q">{f.label}</p>
                    <p className="live-a">{f.value || "—"}</p>
                    {(!f.filled || f.needs_review) && f.note && <p className="sub2">{f.note}</p>}
                  </div>
                </li>
              );
            })}
          </ol>
          <div ref={listEnd} />
        </section>
      </div>

      <footer className="live-foot">
        <button className="btn" onClick={stop} disabled={stopRequested}>{stopRequested ? "Stopping…" : "Stop applying"}</button>
      </footer>
    </div>
  );
}
