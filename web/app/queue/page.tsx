"use client";
import { useEffect, useState } from "react";
import { getJSON } from "../lib";

type App = {
  job_id: number; title: string; employer: string; status: string;
  url: string; has_resume: boolean; updated_at: string | null; log: string[];
};

const STATUS_TAG: Record<string, string> = {
  tailored: "ok", submitted: "ok", interview: "ok", offer: "ok",
  rejected: "warn", error: "warn",
};

export default function Queue() {
  const [apps, setApps] = useState<App[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    getJSON<App[]>("/api/applications").then((d) => { setApps(d); setLoading(false); });
  }, []);

  return (
    <>
      <div className="head">
        <div>
          <h1>Apply queue</h1>
          <p>Jobs you’ve tailored a resume for. One-click apply lives on each job’s page in the classic view.</p>
        </div>
      </div>

      {loading ? <div className="loading">Loading…</div> : apps.length === 0 ? (
        <div className="card"><div className="empty">
          Queue is empty. Open a job and hit <b>One-click apply</b> to tailor a resume and add it here.
        </div></div>
      ) : (
        <div className="card" style={{ padding: 0 }}>
          <table>
            <thead>
              <tr><th>Job</th><th>Employer</th><th>Status</th><th>Resume</th><th></th></tr>
            </thead>
            <tbody>
              {apps.map((a) => (
                <tr key={a.job_id}>
                  <td style={{ fontWeight: 550 }}>{a.title}</td>
                  <td className="sub2">{a.employer}</td>
                  <td><span className={`tag ${STATUS_TAG[a.status] || ""}`}>{a.status}</span></td>
                  <td>{a.has_resume ? <a className="btn" href={`/resume/${a.job_id}`} target="_blank" rel="noreferrer">PDF ↗</a> : <span className="sub2">—</span>}</td>
                  <td><a className="btn" href={a.url} target="_blank" rel="noreferrer">Apply ↗</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
