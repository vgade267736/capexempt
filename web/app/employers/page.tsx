"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { CATEGORY_LABEL, CATEGORY_COLOR, getJSON, fmt } from "../lib";

type Emp = {
  slug: string; name: string; category: string; state: string | null; city: string | null;
  lca: number | null; median_wage: number | null; ats: string | null;
  verified: boolean; clearance: boolean; confidence: number; jobs: number;
};

export default function Employers() {
  const [rows, setRows] = useState<Emp[]>([]);
  const [onlyVerified, setOnlyVerified] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getJSON<Emp[]>(`/api/employers?only_verified=${onlyVerified}`).then((d) => { setRows(d); setLoading(false); });
  }, [onlyVerified]);

  return (
    <>
      <div className="head">
        <div>
          <h1>Employer registry</h1>
          <p>Cap-exempt candidates ranked by LCA filings — how much they actually sponsor. Classification is our inference, not a USCIS ruling.</p>
        </div>
      </div>

      <div className="toolbar">
        <label className="check">
          <input type="checkbox" checked={onlyVerified} onChange={(e) => setOnlyVerified(e.target.checked)} />
          Only employers with a live job board
        </label>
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
