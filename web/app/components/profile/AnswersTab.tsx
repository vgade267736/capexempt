"use client";
import { useEffect, useState } from "react";
import { getJSON, postJSON, putJSON } from "../../lib";

type Memory = { id: string; text: string; scope: string; created: string };
type Banked = { question: string; answer: string; updated: string };

async function del(path: string) {
  const r = await fetch(path, { method: "DELETE" });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "delete failed");
}

// Standing instructions the agent follows (scoped to resumes, cover letters or
// applications), and the answers it learned from forms you reviewed.
export function AnswersTab() {
  const [mem, setMem] = useState<Memory[]>([]);
  const [scopes, setScopes] = useState<Record<string, string>>({});
  const [bank, setBank] = useState<Banked[]>([]);
  const [text, setText] = useState("");
  const [scope, setScope] = useState("resumes");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [err, setErr] = useState("");

  const load = () => Promise.all([
    getJSON<{ items: Memory[]; scopes: Record<string, string> }>("/api/memories").then((r) => { setMem(r.items); setScopes(r.scopes); }),
    getJSON<Banked[]>("/api/answers").then(setBank),
  ]).catch((e) => setErr(String(e.message || e)));
  useEffect(() => { load(); }, []);

  async function add() {
    setErr("");
    try { await postJSON("/api/memories", { text, scope }); setText(""); load(); } catch (e) { setErr((e as Error).message); }
  }
  async function saveEdit(kind: "mem" | "bank", id: string) {
    setErr("");
    try {
      if (kind === "mem") await putJSON(`/api/memories/${id}`, { text: draft });
      else await putJSON("/api/answers", { question: id, answer: draft });
      setEditing(null); load();
    } catch (e) { setErr((e as Error).message); }
  }
  async function forget(kind: "mem" | "bank", id: string) {
    setErr("");
    try {
      await del(kind === "mem" ? `/api/memories/${id}` : `/api/answers?question=${encodeURIComponent(id)}`);
      load();
    } catch (e) { setErr((e as Error).message); }
  }

  const row = (kind: "mem" | "bank", id: string, title: React.ReactNode, body: string, since: string) => (
    <li key={kind + id} className="mem-row">
      <div style={{ flex: 1, minWidth: 0 }}>
        {editing === kind + id ? (
          <textarea aria-label="Edit" rows={3} value={draft} onChange={(e) => setDraft(e.target.value)} />
        ) : (
          <div className="mem-text">{title}{body}</div>
        )}
        <div className="sub2">Since {since}</div>
      </div>
      <div className="mem-actions">
        {editing === kind + id ? (
          <><button className="linkish" onClick={() => saveEdit(kind, id)}>Save</button><button className="linkish" onClick={() => setEditing(null)}>Cancel</button></>
        ) : (
          <><button className="linkish" onClick={() => { setEditing(kind + id); setDraft(body); }}>Edit</button>
            <button className="linkish" onClick={() => forget(kind, id)}>Forget</button></>
        )}
      </div>
    </li>
  );

  return (
    <div>
      <div className="card">
        <div className="net-h" style={{ marginBottom: 8 }}>Add something to remember</div>
        <textarea aria-label="Something to remember" rows={3} placeholder="Keep every bullet to two lines" value={text} onChange={(e) => setText(e.target.value)} />
        <div className="toolbar" style={{ marginTop: 10, marginBottom: 0 }}>
          <select aria-label="Where it applies" value={scope} onChange={(e) => setScope(e.target.value)}>
            {Object.entries(scopes).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <button className="btn primary" onClick={add} disabled={!text.trim()}>Add</button>
          <span className="sub2">Followed every time, as long as it doesn&rsquo;t ask the agent to claim something your resume doesn&rsquo;t support.</span>
        </div>
        {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
      </div>

      {Object.entries(scopes).map(([k, label]) => {
        const items = mem.filter((m) => m.scope === k);
        if (!items.length) return null;
        return (
          <div className="card" style={{ marginTop: 14 }} key={k}>
            <div className="net-h">{label}</div>
            <ul className="mem-list">{items.map((m) => row("mem", m.id, null, m.text, m.created))}</ul>
          </div>
        );
      })}

      <div className="card" style={{ marginTop: 14 }}>
        <div className="net-h">Answers from your applications</div>
        <p className="cap" style={{ margin: "6px 0 0" }}>Saved when you submit a reviewed application, and reused on the next form that asks the same question. Consent and certification questions are never saved.</p>
        {bank.length === 0 ? <p className="sub2">None yet.</p> : (
          <ul className="mem-list">
            {bank.map((b) => row("bank", b.question, <b>{b.question} → </b>, b.answer, b.updated))}
          </ul>
        )}
      </div>
    </div>
  );
}
