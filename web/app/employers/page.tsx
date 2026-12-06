"use client";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { CATEGORY_LABEL, CATEGORY_COLOR, CATEGORY_FILTERS, getJSON, postJSON, fmt } from "../lib";

type Emp = {
  slug: string; name: string; category: string; state: string | null; city: string | null;
  lca: number | null; median_wage: number | null; ats: string | null;
  verified: boolean; clearance: boolean; confidence: number; jobs: number;
  added_by_you: boolean; setup_note: string | null;
};

// A company's setup is still running while its note says so.
const SETTING_UP = /^(Waiting|Looking|Found .* fetching)/;
type Facets = { states: string[]; cities: Record<string, string[]> };

export default function Employers() {
  const [rows, setRows] = useState<Emp[]>([]);
  const [onlyVerified, setOnlyVerified] = useState(false);
  const [loading, setLoading] = useState(true);

  const [facets, setFacets] = useState<Facets>({ states: [], cities: {} });
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [state, setState] = useState("");
  const [city, setCity] = useState("");
  const [category, setCategory] = useState("");
  const [reload, setReload] = useState(0);

  // Load the state/city options once.
  useEffect(() => { getJSON<Facets>("/api/employer_facets").then(setFacets); }, []);

  // Debounce the search box so we don't fire a request per keystroke.
  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  const cityOptions = useMemo(() => (state ? facets.cities[state] || [] : []), [state, facets]);

  useEffect(() => {
    setLoading(true);
    const p = new URLSearchParams({ only_verified: String(onlyVerified) });
    if (debouncedQ.trim()) p.set("q", debouncedQ.trim());
    if (state) p.set("state", state);
    if (city) p.set("city", city);
    if (category) p.set("category", category);
    getJSON<Emp[]>(`/api/employers?${p.toString()}`).then((d) => { setRows(d); setLoading(false); });
  }, [onlyVerified, debouncedQ, state, city, category, reload]);

  // While an added company is being set up, refresh to show its progress.
  const busy = rows.some((r) => r.added_by_you && r.setup_note && SETTING_UP.test(r.setup_note));
  useEffect(() => {
    if (!busy) return;
    const t = setInterval(() => setReload((n) => n + 1), 3000);
    return () => clearInterval(t);
  }, [busy]);

  const hasFilters = q || state || city || onlyVerified || category;

  return (
    <>
      <div className="head">
        <div>
          <h1>Companies</h1>
          <p>The companies whose jobs you see. Add any company and jobsmith finds its job board. If you imported H-1B data, sponsors show how often they file, and cap-exempt employers (no lottery) are flagged; that classification is an inference, not a USCIS ruling.</p>
        </div>
      </div>

      <AddCompany onAdded={() => setReload((n) => n + 1)} />

      <div className="toolbar">
        <input
          type="text"
          placeholder="Search employer or city…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <select aria-label="Filter by state" value={state} onChange={(e) => { setState(e.target.value); setCity(""); }}>
          <option value="">All states</option>
          {facets.states.map((s) => <option key={s} value={s}>{s}</option>)}
        </select>
        <select aria-label="Filter by city" value={city} onChange={(e) => setCity(e.target.value)} disabled={!state}>
          <option value="">{state ? "All cities" : "All cities (pick a state)"}</option>
          {cityOptions.map((c) => <option key={c} value={c}>{c}</option>)}
        </select>
        <select aria-label="Filter by employer type" value={category} onChange={(e) => setCategory(e.target.value)}>
          {CATEGORY_FILTERS.map(([k, v]) => <option key={k || "all"} value={k}>{v}</option>)}
        </select>
        <label className="check">
          <input type="checkbox" checked={onlyVerified} onChange={(e) => setOnlyVerified(e.target.checked)} />
          Only with a live job board
        </label>
        {hasFilters && (
          <button
            type="button"
            className="check"
            style={{ background: "none", border: "none", cursor: "pointer", color: "var(--accent, #2a78d6)" }}
            onClick={() => { setQ(""); setState(""); setCity(""); setCategory(""); setOnlyVerified(false); }}
          >
            Clear
          </button>
        )}
        <span className="sub2" style={{ marginLeft: "auto" }}>{rows.length} shown</span>
      </div>

      <div className="card" style={{ padding: 0 }}>
        <table>
          <thead>
            <tr>
              <th>Employer</th><th>Category</th><th className="num">LCA filings</th>
              <th className="num">Median wage</th><th>Job board</th><th className="num">Jobs</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.slug}>
                <td>
                  <div style={{ fontWeight: 550, display: "flex", alignItems: "center", gap: 8 }}>
                    <Link href={`/company/${e.slug}`} className="link">{e.name}</Link>
                    {e.added_by_you && <span className="tag">added by you</span>}
                    {e.clearance && <span className="tag warn">clearance</span>}
                  </div>
                  <div className="sub2">{[e.city, e.state].filter(Boolean).join(", ")}</div>
                  {e.added_by_you && e.setup_note && !e.verified && (
                    <div className="sub2" role="status">
                      {SETTING_UP.test(e.setup_note) && <span className="spinner" />}{e.setup_note}
                      {!SETTING_UP.test(e.setup_note) && <RetrySetup slug={e.slug} onStarted={() => setReload((n) => n + 1)} />}
                    </div>
                  )}
                </td>
                <td>
                  <span className="tag cat" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 3, background: CATEGORY_COLOR[e.category] }} />
                    {CATEGORY_LABEL[e.category] || e.category}
                  </span>
                </td>
                <td className="num">{fmt(e.lca)}</td>
                <td className="num">{e.median_wage ? `$${e.median_wage.toLocaleString()}` : "—"}</td>
                <td>{e.verified ? <span className="tag ok">{e.ats}</span> : <span className="sub2">{e.added_by_you && e.setup_note && SETTING_UP.test(e.setup_note) ? "searching…" : "—"}</span>}</td>
                <td className="num">{e.jobs || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {loading && <div className="loading">Loading…</div>}
      </div>
    </>
  );
}

function AddCompany({ onAdded }: { onAdded: () => void }) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  async function add(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await postJSON<{ slug: string; created: boolean }>("/api/employers", { name, url: url || undefined });
      setMsg(r.created ? `Added ${name}. Looking for its job board…` : `${name} is already here; looking for its job board again.`);
      setName(""); setUrl("");
      onAdded();
    } catch (e2) { setErr((e2 as Error).message); }
    setBusy(false);
  }

  return (
    <form className="card add-company" onSubmit={add} style={{ marginBottom: 14 }}>
      <h3>Add a company</h3>
      <p className="cap">Any company, sponsor or not. jobsmith looks for its Greenhouse, Lever, Ashby, Workday or other job board, checks it really is theirs, and fetches the jobs. A careers page URL helps when the name alone isn&apos;t enough.</p>
      <div className="toolbar" style={{ marginBottom: 0 }}>
        <input type="text" aria-label="Company name" placeholder="Company name, e.g. Stripe" value={name} onChange={(e) => setName(e.target.value)} required />
        <input type="text" aria-label="Careers page URL (optional)" placeholder="Careers page URL (optional)" value={url} onChange={(e) => setUrl(e.target.value)} style={{ minWidth: 280 }} />
        <button className="btn primary" type="submit" disabled={busy || !name.trim()}>{busy ? "Adding…" : "Add company"}</button>
        {msg && <span className="sub2" role="status">{msg}</span>}
      </div>
      {err && <div className="banner" role="alert" style={{ marginTop: 10 }}>{err}</div>}
    </form>
  );
}

function RetrySetup({ slug, onStarted }: { slug: string; onStarted: () => void }) {
  const [busy, setBusy] = useState(false);
  async function retry() {
    const url = window.prompt("Careers page URL for this company (optional; leave empty to search again with a browser):") ?? null;
    if (url === null) return;
    setBusy(true);
    try { await postJSON(`/api/employers/${slug}/setup`, { url: url.trim() || undefined, deep: true }); onStarted(); }
    finally { setBusy(false); }
  }
  return <button type="button" className="chip-clear" onClick={retry} disabled={busy}>Try again</button>;
}
