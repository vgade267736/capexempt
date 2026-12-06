"use client";
import { useEffect, useState } from "react";
import { getJSON, postJSON, putJSON } from "../lib";

export type ProfileInfo = { id: string; name: string; targets: string[]; default: boolean };

// Switch between resume profiles (one per target role), duplicate one into a
// new profile, retarget it, make it the default, or delete it.
export function ProfileBar({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const [profiles, setProfiles] = useState<ProfileInfo[]>([]);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const [targets, setTargets] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = () => getJSON<ProfileInfo[]>("/api/profiles").then((ps) => {
    setProfiles(ps);
    if (!value && ps.length) onChange((ps.find((p) => p.default) || ps[0]).id);
  });
  useEffect(() => { load().catch((e) => setErr(String(e.message || e))); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const cur = profiles.find((p) => p.id === value);
  useEffect(() => { setTargets((cur?.targets || []).join(", ")); }, [cur?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const flash = (m: string) => { setMsg(m); setTimeout(() => setMsg(""), 2500); };

  async function create() {
    if (!newName.trim()) return;
    setErr("");
    try {
      const r = await postJSON<{ id: string }>("/api/profiles", { name: newName.trim(), copy_from: value, targets: [newName.trim()] });
      setNewName(""); setCreating(false); await load(); onChange(r.id);
      flash("Profile created as a copy. Edit its resume below; the feed re-scores in the background.");
    } catch (e) { setErr((e as Error).message); }
  }
  async function saveTargets() {
    setErr("");
    try {
      await putJSON(`/api/profiles/${value}`, { targets: targets.split(",").map((t) => t.trim()).filter(Boolean) });
      await load(); flash("Targets saved. The job feed re-scores in the background.");
    } catch (e) { setErr((e as Error).message); }
  }
  async function makeDefault() {
    try { await putJSON(`/api/profiles/${value}`, { default: true }); await load(); flash("Default profile updated."); }
    catch (e) { setErr((e as Error).message); }
  }
  async function remove() {
    if (!cur || !window.confirm(`Delete the "${cur.name}" profile? Its resume content is removed; applications keep their PDFs.`)) return;
    try {
      const r = await fetch(`/api/profiles/${value}`, { method: "DELETE" });
      if (!r.ok) throw new Error((await r.json()).error || "delete failed");
      const ps: ProfileInfo[] = await r.json(); setProfiles(ps);
      onChange((ps.find((p) => p.default) || ps[0]).id);
    } catch (e) { setErr((e as Error).message); }
  }

  return (
    <div className="card" style={{ marginBottom: 14 }}>
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <label className="sr-only" htmlFor="profile-pick">Resume profile</label>
        <select id="profile-pick" value={value} onChange={(e) => onChange(e.target.value)}>
          {profiles.map((p) => <option key={p.id} value={p.id}>{p.name}{p.default ? " (default)" : ""}</option>)}
        </select>
        {cur && !cur.default && <button className="btn" onClick={makeDefault}>Make default</button>}
        {creating ? (
          <>
            <input type="text" aria-label="New profile name" placeholder="e.g. Data Engineer" value={newName} onChange={(e) => setNewName(e.target.value)} />
            <button className="btn primary" onClick={create} disabled={!newName.trim()}>Create copy</button>
            <button className="btn" onClick={() => setCreating(false)}>Cancel</button>
          </>
        ) : (
          <button className="btn" onClick={() => setCreating(true)}>+ New profile from this one</button>
        )}
        {profiles.length > 1 && <button className="btn" onClick={remove}>Delete</button>}
      </div>
      <div className="toolbar" style={{ marginBottom: 0 }}>
        <label className="field" style={{ flex: 1 }}>
          <span>Target roles for this profile (comma-separated). Leave empty to use the titles on the resume.</span>
          <input type="text" value={targets} onChange={(e) => setTargets(e.target.value)} />
        </label>
        <button className="btn" style={{ alignSelf: "flex-end" }} onClick={saveTargets}>Save targets</button>
      </div>
      {msg && <p className="sub2" role="status" style={{ marginTop: 8 }}>{msg}</p>}
      {err && <div className="banner" role="alert" style={{ marginTop: 8 }}>{err}</div>}
    </div>
  );
}
