"use client";
import { useEffect, useState } from "react";
import { getJSON, postJSON, putJSON } from "../../lib";

// How cover letters are written: on/off, standing instructions, and a letter
// of the user's own whose voice the generator should match.
export function CoverLetterTab({ pid }: { pid: string }) {
  const [on, setOn] = useState(false);
  const [instr, setInstr] = useState("");
  const [sample, setSample] = useState("");
  const [saved, setSaved] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [preview, setPreview] = useState<{ title: string; company: string; letter: string } | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    getJSON<{ apply_style: Record<string, any>; cover_letter_prefs: Record<string, string> }>("/api/candidate").then((c) => {
      setOn(!!c.apply_style?.cover_letter);
      setInstr(c.cover_letter_prefs?.instructions || ""); setSample(c.cover_letter_prefs?.sample || "");
      setSaved(JSON.stringify([!!c.apply_style?.cover_letter, c.cover_letter_prefs?.instructions || "", c.cover_letter_prefs?.sample || ""]));
    }).catch((e) => setErr(String(e.message || e)));
  }, []);
  const dirty = JSON.stringify([on, instr, sample]) !== saved;

  async function save() {
    setErr(""); setMsg("");
    try {
      await putJSON("/api/candidate", { apply_style: { cover_letter: on }, cover_letter_prefs: { instructions: instr, sample } });
      setSaved(JSON.stringify([on, instr, sample])); setMsg("Saved.");
    } catch (e) { setErr((e as Error).message); }
  }
  async function runPreview() {
    setBusy(true); setErr("");
    try { setPreview(await postJSON(`/api/cover_letter/preview?profile=${encodeURIComponent(pid)}`, {})); }
    catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }

  return (
    <div className="card">
      <label className="check top">
        <input type="checkbox" checked={on} onChange={(e) => setOn(e.target.checked)} />
        <span><b>Write a cover letter for each application</b>, from your real experience, and attach it where the form allows. Any sentence with a number your resume doesn&rsquo;t back is dropped.</span>
      </label>
      <label className="field" style={{ marginTop: 14 }}>
        <span>Instructions for every letter</span>
        <textarea rows={3} placeholder="e.g. Keep it under 200 words. Mention I'm open to relocating. No buzzwords." value={instr} onChange={(e) => setInstr(e.target.value)} />
      </label>
      <label className="field" style={{ marginTop: 12 }}>
        <span>A cover letter you wrote (optional; used for tone and voice only)</span>
        <textarea rows={8} value={sample} onChange={(e) => setSample(e.target.value)} />
      </label>
      <div className="toolbar" style={{ marginTop: 12, marginBottom: 0 }}>
        <button className="btn primary" onClick={save} disabled={!dirty}>Save</button>
        <button className="btn" onClick={runPreview} disabled={busy || dirty} title={dirty ? "Save first" : ""}>
          {busy ? <><span className="spinner" />Writing…</> : "Preview with my best-matching job"}
        </button>
        {msg && <span className="tag ok">{msg}</span>}
      </div>
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
      {preview && (
        <div className="subcard" style={{ marginTop: 14 }}>
          <div className="sub2" style={{ marginBottom: 6 }}>Sample for {preview.title} at {preview.company} (not saved or sent)</div>
          <p style={{ whiteSpace: "pre-line", margin: 0, fontSize: 13.5 }}>{preview.letter}</p>
        </div>
      )}
    </div>
  );
}
