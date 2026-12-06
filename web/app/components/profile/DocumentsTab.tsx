"use client";
import { useEffect, useRef, useState } from "react";
import { getJSON, upload } from "../../lib";

type Doc = { id: string; category: string; name: string; size: number; added: string };
type Resp = { items: Doc[]; categories: Record<string, string>; usage: { count: number; bytes: number; max_docs: number; max_bytes: number } };
const DESC: Record<string, string> = {
  photo: "A professional headshot, for employers that ask for a photo.",
  transcripts: "An unofficial or official transcript, or proof of enrollment.",
  references: "A list of references or reference letters.",
  certificates: "Diplomas, degree certificates, licences, and professional or language certificates.",
  samples: "A portfolio, writing sample or example of your work.",
  other: "Anything else; when a form asks for something unlisted, you'll be asked which to send.",
};
const ID_DOC = /passport|driver'?s?[ _-]?licen|\bssn\b|social[ _-]?security|national[ _-]?id|aadha?r|\bvisa[ _-]?stamp|\bi-?94\b|\bi-?20\b|\bead[ _-]?card/i;
const kb = (n: number) => (n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);

export function DocumentsTab() {
  const [d, setD] = useState<Resp | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState("");
  const inputs = useRef<Record<string, HTMLInputElement | null>>({});
  const load = () => getJSON<Resp>("/api/documents").then(setD).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);

  async function add(cat: string, file: File) {
    setErr("");
    // Same checks as the server, done first so a bad pick never uploads.
    if (ID_DOC.test(file.name)) { setErr("That looks like an identity document. Don't upload IDs here; employers ask for those on their own forms."); return; }
    if (file.size > 10 * 1024 * 1024) { setErr("That file is over 10 MB."); return; }
    if (d && d.usage.bytes + file.size > d.usage.max_bytes) { setErr("That would go over the 40 MB total; remove a document first."); return; }
    setBusy(cat);
    try { const f = new FormData(); f.append("file", file); f.append("category", cat); await upload("/api/documents", f); await load(); }
    catch (e) { setErr((e as Error).message); }
    setBusy("");
  }
  async function remove(id: string) {
    setErr("");
    const r = await fetch(`/api/documents/${id}`, { method: "DELETE" });
    if (!r.ok) setErr("Couldn't remove that document."); else load();
  }

  if (!d) return <div className="loading">{err || "Loading…"}</div>;
  return (
    <div>
      <p style={{ fontSize: 15, maxWidth: 680, margin: "0 0 6px" }}>
        Some employers ask for more than a resume. Add these once: when an application asks for a photo or a transcript, the agent
        attaches yours, and for anything else it asks you which one to send.
      </p>
      <p className="sub2" style={{ marginTop: 0 }}>
        {d.usage.count} of {d.usage.max_docs} documents · {kb(d.usage.bytes)} of {kb(d.usage.max_bytes)} used. Never add an ID card,
        passport or driver&rsquo;s licence here; employers ask for those on their own forms.
      </p>
      {err && <div className="banner" role="alert">{err}</div>}
      <div className="doc-list">
        {Object.entries(d.categories).map(([cat, label]) => {
          const docs = d.items.filter((x) => x.category === cat);
          return (
            <section key={cat} className="doc-cat" aria-label={label}>
              <div className="doc-head">
                <div>
                  <div className="net-h">{label}</div>
                  <p className="cap" style={{ margin: "4px 0 0" }}>{DESC[cat]}</p>
                </div>
                <input ref={(el) => { inputs.current[cat] = el; }} type="file" hidden accept=".pdf,.docx,.doc,.png,.jpg,.jpeg,.txt"
                  aria-label={`Add ${label}`} onChange={(e) => { const f = e.target.files?.[0]; if (f) add(cat, f); e.target.value = ""; }} />
                <button className="btn" disabled={!!busy || d.usage.count >= d.usage.max_docs} onClick={() => inputs.current[cat]?.click()}>
                  {busy === cat ? <><span className="spinner" />Uploading…</> : "Add"}
                </button>
              </div>
              {docs.map((x) => (
                <div key={x.id} className="doc-item">
                  <a className="link" href={`/api/documents/${x.id}`}>{x.name}</a>
                  <span className="sub2">{kb(x.size)} · added {x.added}</span>
                  <button className="linkish" onClick={() => remove(x.id)} aria-label={`Remove ${x.name}`}>Remove</button>
                </div>
              ))}
            </section>
          );
        })}
      </div>
    </div>
  );
}
