"use client";
import { useEffect, useState } from "react";
import { getJSON, postJSON } from "../lib";

type Outreach = {
  contacts?: { who: string; why: string; linkedin: string; google: string }[];
  connection_note?: string; message?: string; talking_points?: string[];
};

// Who to contact about a job (search links you open yourself, no scraping)
// and drafted messages written from your resume facts.
export function NetworkPanel({ jobId, profile }: { jobId: number; profile?: string }) {
  const [o, setO] = useState<Outreach | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [copied, setCopied] = useState("");

  useEffect(() => { getJSON<Outreach>(`/api/jobs/${jobId}/outreach`).then(setO).catch(() => setO({})); }, [jobId]);

  async function draft() {
    setBusy(true); setErr("");
    try { setO(await postJSON<Outreach>(`/api/jobs/${jobId}/outreach${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`, {})); }
    catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }
  async function copy(label: string, text: string) {
    try { await navigator.clipboard.writeText(text); setCopied(label); setTimeout(() => setCopied(""), 1500); } catch { /* clipboard blocked */ }
  }

  if (!o) return <div className="sub2">Loading…</div>;
  const has = !!o.contacts?.length;
  return (
    <div className="net">
      {err && <div className="banner" role="alert">{err}</div>}
      {!has ? (
        <button className="btn small" onClick={draft} disabled={busy}>{busy ? <><span className="spinner" />Drafting…</> : "Find people and draft messages"}</button>
      ) : (
        <>
          <ul className="net-contacts">
            {o.contacts!.map((c) => (
              <li key={c.who}>
                <b>{c.who}</b> <span className="sub2">{c.why}</span>
                <span className="net-links">
                  <a className="linkish" href={c.linkedin} target="_blank" rel="noreferrer">LinkedIn ↗</a>
                  <a className="linkish" href={c.google} target="_blank" rel="noreferrer">Google ↗</a>
                </span>
              </li>
            ))}
          </ul>
          {o.connection_note && (
            <div className="net-msg">
              <div className="net-h">Connection note <span className="sub2">{o.connection_note.length}/300</span>
                <button className="linkish" onClick={() => copy("note", o.connection_note!)}>{copied === "note" ? "Copied" : "Copy"}</button></div>
              <p>{o.connection_note}</p>
            </div>
          )}
          {o.message && (
            <div className="net-msg">
              <div className="net-h">Message <button className="linkish" onClick={() => copy("msg", o.message!)}>{copied === "msg" ? "Copied" : "Copy"}</button></div>
              <p style={{ whiteSpace: "pre-line" }}>{o.message}</p>
            </div>
          )}
          {!!o.talking_points?.length && (
            <div className="net-msg"><div className="net-h">Talking points</div><ul className="ev">{o.talking_points.map((t, i) => <li key={i}>{t}</li>)}</ul></div>
          )}
          <button className="linkish" onClick={draft} disabled={busy}>{busy ? "Redrafting…" : "Redraft"}</button>
        </>
      )}
    </div>
  );
}
