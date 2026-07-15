"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { CATEGORY_LABEL, CATEGORY_COLOR, getJSON } from "../lib";

type Job = {
  id: number; title: string; employer: string; employer_slug: string; category: string;
  location: string | null; remote: boolean; relevance: number; posted_on: string | null;
  url: string; ats: string | null; clearance: boolean; lca: number | null; queued: boolean;
};

export default function Jobs() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [q, setQ] = useState("");
  const [minScore, setMinScore] = useState(0.5);
  const [category, setCategory] = useState("");
  const [remote, setRemote] = useState(false);
  const [risky, setRisky] = useState(false);
  const [sort, setSort] = useState("relevance");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const p = new URLSearchParams({
      q, min_score: String(minScore), category,
      remote: String(remote), include_risky: String(risky), sort, limit: "150",
    });
    setLoading(true);
    getJSON<Job[]>(`/api/jobs?${p}`).then((d) => { setJobs(d); setLoading(false); });
  }, [q, minScore, category, remote, risky, sort]);

  return (
    <>
      <div className="head">
        <div>
          <h1>Jobs</h1>
          <p>Ranked roles at likely cap-exempt employers. Postings that rule out sponsorship are already filtered out.</p>
        </div>
      </div>

      <div className="toolbar">
        <input type="text" placeholder="Search titles…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>
          {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}>
          <option value={0.35}>Score ≥ 0.35</option>
          <option value={0.5}>Score ≥ 0.50</option>
          <option value={0.7}>Score ≥ 0.70</option>
          <option value={0.9}>Score ≥ 0.90</option>
        </select>
        <label className="check"><input type="checkbox" checked={remote} onChange={(e) => setRemote(e.target.checked)} /> Remote</label>
        <label className="check"><input type="checkbox" checked={risky} onChange={(e) => setRisky(e.target.checked)} /> Include clearance-gated</label>
        <select value={sort} onChange={(e) => setSort(e.target.value)} title="Sort order">
          <option value="relevance">Sort: relevance</option>
          <option value="recent">Sort: newest posted</option>
        </select>
        <span className="sub2" style={{ marginLeft: "auto" }}>{jobs.length} shown</span>
      </div>

      <div className="card" style={{ padding: 0 }}>
        <table>
          <thead>
            <tr>
              <th className="num">Score</th><th>Title</th><th>Employer</th>
              <th>Location</th><th>Posted</th><th></th>
            </tr>
          </thead>
          <tbody>
            {jobs.map((j) => (
              <tr key={j.id}>
                <td className="num"><span className="score">{j.relevance.toFixed(2)}</span></td>
                <td>
                  <div style={{ fontWeight: 550 }}>{j.title}</div>
                  <div className="sub2">
                    {j.remote && <span className="tag remote" style={{ marginRight: 6 }}>remote</span>}
                    {j.clearance && <span className="tag warn" style={{ marginRight: 6 }}>clearance</span>}
                    {j.queued && <span className="tag ok">queued</span>}
                  </div>
                </td>
                <td>
                  <span style={{ display: "inline-flex", alignItems: "center", gap: 7 }}>
                    <span style={{ width: 8, height: 8, borderRadius: 3, background: CATEGORY_COLOR[j.category] }} />
                    <Link href={`/company/${j.employer_slug}`} className="link">{j.employer}</Link>
                  </span>
                  <div className="sub2">{j.lca ? `${j.lca.toLocaleString()} LCA filings` : ""}{j.ats ? ` · ${j.ats}` : ""}</div>
                </td>
                <td className="sub2">{j.location || "—"}</td>
                <td className="sub2">{(j.posted_on || "").replace("Posted ", "")}</td>
                <td><a className="btn" href={j.url} target="_blank" rel="noreferrer">Open ↗</a></td>
              </tr>
            ))}
          </tbody>
        </table>
        {!loading && jobs.length === 0 && <div className="empty">No jobs match. Lower the minimum score, or run <code>capex crawl</code>.</div>}
        {loading && <div className="loading">Loading…</div>}
      </div>
    </>
  );
}
