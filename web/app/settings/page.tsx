"use client";
import { useEffect, useMemo, useState } from "react";
import { getJSON, putJSON } from "../lib";
import { AgentSettings } from "../components/AgentSettings";

type ProviderInfo = { id: string; label: string; models: string[]; env: string; has_key: boolean };
type SubmitMode = "review" | "auto";
type Settings = { provider: string; model: string; submit_mode: SubmitMode; providers: ProviderInfo[] };

export default function SettingsPage() {
  const [data, setData] = useState<Settings | null>(null);
  const [provider, setProvider] = useState("");
  const [model, setModel] = useState("");
  const [keys, setKeys] = useState<Record<string, string>>({});
  const [submitMode, setSubmitMode] = useState<SubmitMode>("review");
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [err, setErr] = useState("");

  function apply(s: Settings) {
    setData(s);
    setProvider(s.provider);
    setModel(s.model);
    setSubmitMode(s.submit_mode || "review");
    setKeys({});
  }

  useEffect(() => { getJSON<Settings>("/api/settings").then(apply).catch(() => setErr("Couldn't load settings.")); }, []);

  // How the agent edits your resume per job. Stored with your candidate data,
  // not the model settings, so it's saved alongside them by the same button.
  const [edits, setEdits] = useState<"none" | "honest" | "aggressive">("honest");
  const [autoApprove, setAutoApprove] = useState(true);
  useEffect(() => {
    getJSON<{ apply_style: { resume_edits?: string; auto_approve_edits?: boolean } }>("/api/candidate").then((c) => {
      const e = c.apply_style?.resume_edits;
      setEdits(e === "none" || e === "aggressive" ? e : "honest");
      setAutoApprove(c.apply_style?.auto_approve_edits !== false);
    }).catch(() => {});
  }, []);

  const current = useMemo(
    () => data?.providers.find((p) => p.id === provider),
    [data, provider],
  );

  function changeProvider(id: string) {
    setProvider(id);
    const p = data?.providers.find((x) => x.id === id);
    if (p && !p.models.includes(model)) setModel(p.models[0] || "");
  }

  async function save() {
    setStatus("saving"); setErr("");
    // Only send keys the user actually typed — empty fields leave stored keys intact.
    const sendKeys: Record<string, string> = {};
    for (const [k, v] of Object.entries(keys)) if (v.trim()) sendKeys[k] = v.trim();
    try {
      const s = await putJSON<Settings>("/api/settings", { provider, model, submit_mode: submitMode, keys: sendKeys });
      await putJSON("/api/candidate", { apply_style: { resume_edits: edits, auto_approve_edits: autoApprove } });
      apply(s);
      setStatus("saved");
      setTimeout(() => setStatus("idle"), 2500);
    } catch {
      setStatus("error"); setErr("Save failed.");
    }
  }

  if (!data) return <div className="loading">{err || "Loading…"}</div>;

  return (
    <>
      <div className="head">
        <div>
          <h1>Settings</h1>
          <p>Choose which model powers resume import, bullet drafting, and tailoring — and use your own API key so the cost is on your account. Keys are stored locally and never shown again after saving.</p>
        </div>
      </div>

      <div className="card">
        <h3>Model</h3>
        <div className="field-grid" style={{ marginTop: 10 }}>
          <label className="field">
            <span>Provider</span>
            <select aria-label="LLM provider" value={provider} onChange={(e) => changeProvider(e.target.value)}>
              {data.providers.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
            </select>
          </label>
          <label className="field">
            <span>Model</span>
            <select aria-label="Model" value={model} onChange={(e) => setModel(e.target.value)}>
              {/* A stored model outside the curated list still shows as the current choice. */}
              {current && !current.models.includes(model) && model && (
                <option value={model}>{model}</option>
              )}
              {(current?.models || []).map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
          </label>
        </div>
        {current && !current.has_key && !keys[current.id]?.trim() && (
          <div className="banner" style={{ marginTop: 12 }}>
            No API key set for {current.label} — add one below, or the AI features will return an error.
          </div>
        )}
      </div>

      <div className="card" style={{ marginTop: 14 }}>
        <h3>API keys</h3>
        <p className="cap">One per provider. Bring your own key; it's saved to a gitignored local file and masked on reload.</p>
        <div style={{ display: "flex", flexDirection: "column", gap: 10, marginTop: 8 }}>
          {data.providers.map((p) => (
            <label className="field" key={p.id}>
              <span>
                {p.label}{" "}
                {p.has_key
                  ? <span className="tag ok">key set</span>
                  : <span className="tag warn">no key</span>}
                <span className="sub2" style={{ marginLeft: 8 }}>env: {p.env}</span>
              </span>
              <input
                type="password"
                aria-label={`${p.label} API key`}
                value={keys[p.id] || ""}
                onChange={(e) => setKeys((k) => ({ ...k, [p.id]: e.target.value }))}
                placeholder={p.has_key ? "•••••••• (leave blank to keep)" : `Paste your ${p.label} key`}
                autoComplete="off"
              />
            </label>
          ))}
        </div>
      </div>

      <div className="card" style={{ marginTop: 14 }} id="applying">
        <h3>Applying</h3>
        <fieldset className="onb-fs col" style={{ marginTop: 8 }}>
          <legend>Resume changes per job</legend>
          {([["none", "No changes", "Send your resume exactly as it is."],
            ["honest", "Honest (recommended)", "Pick and reword your real experience to mirror each posting. Nothing is added that your resume doesn't support."],
            ["aggressive", "Aggressive", "Also draft bullets for requirements your resume doesn't cover. Each is marked unverified for you to check."]] as const)
            .map(([k, label, desc]) => (
              <label className="check top" key={k}>
                <input type="radio" name="resume_edits" checked={edits === k} onChange={() => setEdits(k)} />
                <span><b>{label}.</b> {desc}</span>
              </label>
            ))}
          <label className="check top" style={{ marginTop: 4 }}>
            <input type="checkbox" checked={autoApprove} disabled={edits === "none"} onChange={(e) => setAutoApprove(e.target.checked)} />
            <span><b>Auto-approve resume edits.</b> Off: the agent pauses after tailoring so you can compare and edit each change before it applies.</span>
          </label>
        </fieldset>
        <p className="cap" style={{ marginBottom: 0 }}>After it fills in an application form:</p>
        <fieldset style={{ border: 0, padding: 0, margin: "8px 0 0", display: "flex", flexDirection: "column", gap: 10 }}>
          <legend className="sr-only">Submit mode</legend>
          <label className="check top">
            <input type="radio" name="submit_mode" value="review" checked={submitMode === "review"} onChange={() => setSubmitMode("review")} />
            <span><b>Review before submit</b> (recommended). It fills every field and stops, so you can read each answer and edit it before you send it.</span>
          </label>
          <label className="check top">
            <input type="radio" name="submit_mode" value="auto" checked={submitMode === "auto"} onChange={() => setSubmitMode("auto")} />
            <span><b>Submit automatically</b> when every required field is filled and no answer was flagged as uncertain. Anything blocked, missing or low-confidence still waits for you.</span>
          </label>
        </fieldset>
      </div>

      <div className="toolbar" style={{ marginTop: 14 }}>
        <button className="btn primary" onClick={save} disabled={status === "saving"}>
          {status === "saving" ? "Saving…" : "Save settings"}
        </button>
        {status === "saved" && <span className="tag ok">Saved.</span>}
        {status === "error" && <span className="tag warn">{err}</span>}
      </div>

      <AgentSettings />
    </>
  );
}
