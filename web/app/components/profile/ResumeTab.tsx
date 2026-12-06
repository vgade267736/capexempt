"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { getJSON, putJSON } from "../../lib";

type Style = { theme: string; font: string | null; size: number; alignment: "left" | "justified"; fit_one_page: boolean; sections: string[] };
type StyleResp = { style: Style; themes: string[]; fonts: string[]; sections: string[]; has_original: boolean; original_name: string | null; optimizing: boolean };
const SECTION_LABEL: Record<string, string> = {
  summary: "Summary", skills: "Skills", experience: "Experience", projects: "Projects",
  education: "Education", certifications: "Certifications", custom: "Custom sections",
};

// The profile's own resume: how it looks (template, font, size, alignment,
// one page, section order) and the file as originally uploaded.
export function ResumeTab({ pid, version }: { pid: string; version: number }) {
  const [d, setD] = useState<StyleResp | null>(null);
  const [view, setView] = useState<"tailored" | "original">("tailored");
  const [rev, setRev] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const q = `profile=${encodeURIComponent(pid)}`;

  useEffect(() => { if (pid) getJSON<StyleResp>(`/api/profile/style?${q}`).then(setD).catch((e) => setErr(String(e.message || e))); }, [pid, version]); // eslint-disable-line react-hooks/exhaustive-deps

  async function set(patch: Partial<Style>) {
    if (!d) return;
    setBusy(true); setErr("");
    try { setD(await putJSON<StyleResp>(`/api/profile/style?${q}`, patch)); setRev((r) => r + 1); }
    catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }
  function move(i: number, dir: -1 | 1) {
    if (!d) return;
    const s = [...d.style.sections]; const j = i + dir;
    if (j < 0 || j >= s.length) return;
    [s[i], s[j]] = [s[j], s[i]]; set({ sections: s });
  }

  if (!d) return <div className="loading">{err || "Loading…"}</div>;
  const st = d.style;
  const src = `/api/profile/resume.pdf?${q}&r=${rev}-${version}`;

  return (
    <div>
      <div className="resume-top">
        <div className="seg" role="radiogroup" aria-label="Resume version">
          <button type="button" role="radio" aria-checked={view === "tailored"} className={view === "tailored" ? "on" : ""} onClick={() => setView("tailored")}>Agent version</button>
          <button type="button" role="radio" aria-checked={view === "original"} className={view === "original" ? "on" : ""} onClick={() => setView("original")}>Original upload</button>
        </div>
        <span className="sub2">
          {d.optimizing ? <>Optimization is on, so this version is tailored for each job. </> : <>Optimization is off: this exact resume is sent. </>}
          <Link className="link" href="/settings#applying">Change</Link>
        </span>
      </div>

      {view === "original" ? (
        d.has_original ? (
          d.original_name?.endsWith(".pdf")
            ? <iframe title="Original resume" className="pdf-frame" src={`/api/profile/original?${q}`} />
            : <div className="card"><div className="empty">Your original is a Word file. <a className="link" href={`/api/profile/original?${q}`}>Download it ↗</a></div></div>
        ) : <div className="card"><div className="empty">No original upload is kept for this profile yet. Use <b>Replace</b> to upload your resume.</div></div>
      ) : (
        <>
          <div className="style-bar" role="toolbar" aria-label="Resume style">
            <label className="style-item"><span>Template</span>
              <select aria-label="Template" value={st.theme} onChange={(e) => set({ theme: e.target.value })}>
                {d.themes.map((t) => <option key={t} value={t}>{t}</option>)}
              </select></label>
            <label className="style-item"><span>Font</span>
              <select aria-label="Font" value={st.font || ""} onChange={(e) => set({ font: e.target.value || null })}>
                <option value="">Template default</option>
                {d.fonts.map((f) => <option key={f} value={f}>{f}</option>)}
              </select></label>
            <span className="style-item"><span>Size</span>
              <button className="icon-btn" aria-label="Smaller text" onClick={() => set({ size: Math.max(8, st.size - 0.5) })}>−</button>
              <b style={{ minWidth: 44, textAlign: "center" }}>{st.size}pt</b>
              <button className="icon-btn" aria-label="Larger text" onClick={() => set({ size: Math.min(12, st.size + 0.5) })}>+</button></span>
            <span className="style-item"><span>Align</span>
              <span className="seg small" role="radiogroup" aria-label="Alignment">
                {(["left", "justified"] as const).map((a) => (
                  <button key={a} type="button" role="radio" aria-checked={st.alignment === a} className={st.alignment === a ? "on" : ""} onClick={() => set({ alignment: a })}>{a === "left" ? "Left" : "Justified"}</button>
                ))}
              </span></span>
            <label className="style-item check"><input type="checkbox" checked={st.fit_one_page} onChange={(e) => set({ fit_one_page: e.target.checked })} /> Fit to one page</label>
            <details className="chip-menu">
              <summary className="chip">Sections</summary>
              <div className="chip-pop" role="group" aria-label="Section order">
                {st.sections.map((s, i) => (
                  <div key={s} className="sec-row">
                    <span>{SECTION_LABEL[s] || s}</span>
                    <button className="icon-btn" aria-label={`Move ${SECTION_LABEL[s]} up`} disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
                    <button className="icon-btn" aria-label={`Move ${SECTION_LABEL[s]} down`} disabled={i === st.sections.length - 1} onClick={() => move(i, 1)}>↓</button>
                  </div>
                ))}
              </div>
            </details>
            {busy && <span className="sub2"><span className="spinner" />Rendering…</span>}
          </div>
          {err && <div className="banner" role="alert">{err}</div>}
          <iframe key={src} title="Resume preview" className="pdf-frame" src={src} />
        </>
      )}
    </div>
  );
}
