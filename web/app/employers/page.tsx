"use client";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { CATEGORY_LABEL, CATEGORY_COLOR, CATEGORY_FILTERS, getJSON, fmt } from "../lib";

type Emp = {
  slug: string; name: string; category: string; state: string | null; city: string | null;
  lca: number | null; median_wage: number | null; ats: string | null;
  verified: boolean; clearance: boolean; confidence: number; jobs: number;
};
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
  }, [onlyVerified, debouncedQ, state, city, category]);

  const hasFilters = q || state || city || onlyVerified || category;

  return (
    <>
      <div className="head">
        <div>
          <h1>Employer registry</h1>
          <p>H-1B sponsors ranked by LCA filings, which shows how much they actually sponsor. Cap-exempt employers skip the lottery. That classification is our inference, not a USCIS ruling.</p>
        </div>
      </div>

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
                    {e.clearance && <span className="tag warn">clearance</span>}
                  </div>
                  <div className="sub2">{[e.city, e.state].filter(Boolean).join(", ")}</div>
                </td>
                <td>
                  <span className="tag cat" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 3, background: CATEGORY_COLOR[e.category] }} />
                    {CATEGORY_LABEL[e.category] || e.category}
                  </span>
                </td>
                <td className="num">{fmt(e.lca)}</td>
                <td className="num">{e.median_wage ? `$${e.median_wage.toLocaleString()}` : "—"}</td>
                <td>{e.verified ? <span className="tag ok">{e.ats}</span> : <span className="sub2">—</span>}</td>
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
