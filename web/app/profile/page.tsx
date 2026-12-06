"use client";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { getJSON, putJSON, upload } from "../lib";
import { ProfileBar } from "../components/ProfileBar";
import { ResumeTab } from "../components/profile/ResumeTab";
import { CoverLetterTab } from "../components/profile/CoverLetterTab";
import { DetailsTab } from "../components/profile/DetailsTab";
import { AnswersTab } from "../components/profile/AnswersTab";
import { DocumentsTab } from "../components/profile/DocumentsTab";

const TABS: [string, string][] = [
  ["resume", "Resume"], ["cover", "Cover letter"], ["details", "Profile details"],
  ["answers", "Answers I remember"], ["documents", "Documents"],
];

function ProfilePage() {
  const router = useRouter();
  const params = useSearchParams();
  const view = TABS.some(([k]) => k === params.get("view")) ? params.get("view")! : "resume";
  const [pid, setPid] = useState("");
  const [profiles, setProfiles] = useState<{ id: string; name: string; default: boolean }[]>([]);
  const [manage, setManage] = useState(false);
  const [version, setVersion] = useState(0);
  const [replacing, setReplacing] = useState(false);
  const [err, setErr] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);

  const loadProfiles = () => getJSON<{ id: string; name: string; default: boolean }[]>("/api/profiles").then((ps) => {
    setProfiles(ps);
    setPid((cur) => cur || (ps.find((p) => p.default) || ps[0])?.id || "default");
  });
  useEffect(() => { loadProfiles().catch(() => setPid("default")); }, []);

  const go = (v: string) => router.replace(`/profile?view=${v}`, { scroll: false });

  async function replace(file: File) {
    setReplacing(true); setErr("");
    try {
      const f = new FormData(); f.append("file", file);
      const parsed = await upload<Record<string, unknown>>(`/api/profile/import?profile=${encodeURIComponent(pid)}`, f);
      await putJSON(`/api/profile?profile=${encodeURIComponent(pid)}`, parsed);
      setVersion((x) => x + 1);
    } catch (e) { setErr((e as Error).message); }
    setReplacing(false);
  }

  const cur = profiles.find((p) => p.id === pid);
  return (
    <>
      <div className="profile-head">
        <h1>Profile</h1>
        <div className="profile-pick">
          <label className="sr-only" htmlFor="pp">Resume profile</label>
          <select id="pp" className="chip" value={pid} onChange={(e) => { setPid(e.target.value); setVersion((x) => x + 1); }}>
            {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}{p.default ? " (default)" : ""}</option>)}
          </select>
          <button className="linkish" onClick={() => setManage(!manage)} aria-expanded={manage}>{manage ? "Done" : "Manage profiles"}</button>
        </div>
        {view === "resume" && (
          <div className="profile-actions">
            <input ref={fileRef} type="file" hidden accept=".pdf,.docx" aria-label="Replace resume"
              onChange={(e) => { const f = e.target.files?.[0]; if (f) replace(f); e.target.value = ""; }} />
            <button className="btn" disabled={replacing || !pid} onClick={() => fileRef.current?.click()}
              title="Upload a new resume; its contents replace this profile's resume details">
              {replacing ? <><span className="spinner" />Reading resume…</> : "Replace"}
            </button>
            <a className="btn primary" href={`/api/profile/resume.pdf?profile=${encodeURIComponent(pid)}&v=${version}`} download>Download</a>
          </div>
        )}
      </div>
      {manage && pid && <ProfileBar value={pid} onChange={(id) => { setPid(id); setVersion((x) => x + 1); loadProfiles(); }} />}
      {err && <div className="banner" role="alert">{err}</div>}

      <nav className="tabs" aria-label="Profile sections">
        {TABS.map(([k, label]) => (
          <button key={k} type="button" className={view === k ? "on" : ""} aria-current={view === k ? "page" : undefined} onClick={() => go(k)}>{label}</button>
        ))}
      </nav>

      {!pid ? <div className="loading">Loading…</div> : (
        <div key={`${pid}-${version}`}>
          {view === "resume" && <ResumeTab pid={pid} version={version} />}
          {view === "cover" && <CoverLetterTab pid={pid} />}
          {view === "details" && <DetailsTab pid={pid} />}
          {view === "answers" && <AnswersTab />}
          {view === "documents" && <DocumentsTab />}
        </div>
      )}
      {cur && <p className="sub2" style={{ marginTop: 18 }}>Editing the <b>{cur.name}</b> profile. Contact details, preferences, answers and documents are shared by all profiles.</p>}
    </>
  );
}

export default function Page() {
  return <Suspense fallback={<div className="loading">Loading…</div>}><ProfilePage /></Suspense>;
}
