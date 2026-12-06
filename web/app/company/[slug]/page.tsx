"use client";
import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { CATEGORY_LABEL, CATEGORY_COLOR, getJSON, fmt } from "../../lib";
import { SIGNAL_LABEL, WorkAuth } from "../../components/WorkAuth";

type Company = {
  employer: {
    slug: string; name: string; category: string; state: string | null; city: string | null;
    lca: number | null; median_wage: number | null; ats: string | null; domain: string | null;
    verified: boolean; clearance: boolean; confidence: number; evidence: string[]; notes: string | null;
  };
  matched_jobs: { id: number; title: string; location: string | null; remote: boolean;
    relevance: number; posted_on: string | null; url: string; signals: string[] }[];
  work_auth: { postings: number; signals: Record<string, number>; excludes_you: string[] };
};
type Live = { jobs: { title: string; location: string | null; url: string; remote: boolean }[];
  error?: string; cached?: boolean };

export default function CompanyPage() {
  const { slug } = useParams<{ slug: string }>();
  const [data, setData] = useState<Company | null>(null);
  const [tab, setTab] = useState<"matched" | "all">("matched");
  const [live, setLive] = useState<Live | null>(null);
  const [liveLoading, setLiveLoading] = useState(false);

  useEffect(() => {
    getJSON<Company>(`/api/company/${slug}`).then(setData);
  }, [slug]);

  function loadLive() {
    if (live || liveLoading) return;
    setLiveLoading(true);
    getJSON<Live>(`/api/company/${slug}/live?limit=500`).then((d) => { setLive(d); setLiveLoading(false); });
  }

  if (!data) return <div className="loading">Loading…</div>;
  if (!data.employer) return <div className="loading">Company not found.</div>;
  const e = data.employer;

  return (
    <>
      <div className="head">
        <div>
          <Link href="/employers" className="sub2">← Employers</Link>
          <h1 style={{ marginTop: 8, display: "flex", alignItems: "center", gap: 10 }}>
            {e.name}
            {e.clearance && <span className="tag warn">clearance-gated</span>}
          </h1>
          <p>
            {[e.city, e.state].filter(Boolean).join(", ")} ·{" "}
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
              <span style={{ width: 8, height: 8, borderRadius: 3, background: CATEGORY_COLOR[e.category] }} />
              {CATEGORY_LABEL[e.category] || e.category}
            </span>
          </p>
        </div>
        {e.domain && <a className="btn" href={`https://${e.domain}`} target="_blank" rel="noreferrer">{e.domain} ↗</a>}
      </div>

      <div className="grid cards-4">
        <Mini label="H-1B filings" value={fmt(e.lca)} sub={e.lca ? "certified LCAs on record" : "no H-1B data"} />
        <Mini label="Median wage" value={e.median_wage ? `$${e.median_wage.toLocaleString()}` : "—"} sub={e.median_wage ? "from H-1B filings" : "no H-1B data"} />
        <Mini label="H-1B status" value={CATEGORY_LABEL[e.category] || e.category} sub={e.lca ? `${Math.round(e.confidence * 100)}% confidence` : "not a known sponsor"} />
        <Mini label="Job board" value={e.verified ? (e.ats || "live") : "—"} sub={e.verified ? "crawlable" : "not resolved"} />
      </div>

      <WorkAuthCard d={data} />

      <div className="card" style={{ marginTop: 14 }}>
        <h3>{["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research"].includes(e.category) ? "Why this employer is likely cap-exempt" : "Where this company's data comes from"}</h3>
        <p className="cap">H-1B classifications are an inference with the evidence behind them, not a USCIS ruling.</p>
        <ul className="ev">{e.evidence.map((x, i) => <li key={i}>{x}</li>)}</ul>
        {e.clearance && (
          <p style={{ color: "var(--serious)", fontSize: 13, marginTop: 8 }}>
            ⚠ Most technical roles here require a security clearance (US citizens only).
          </p>
        )}
      </div>

      <div className="toolbar" style={{ marginTop: 20 }}>
        <button className={`btn ${tab === "matched" ? "primary" : ""}`} onClick={() => setTab("matched")}>
          Matched roles ({data.matched_jobs.length})
        </button>
        <button className={`btn ${tab === "all" ? "primary" : ""}`} onClick={() => { setTab("all"); loadLive(); }}>
          All openings{live ? ` (${live.jobs.length})` : ""}
        </button>
      </div>

      {tab === "matched" ? (
        <JobTable
          rows={data.matched_jobs.map((j) => ({ title: j.title, location: j.location, url: j.url, remote: j.remote, relevance: j.relevance, posted_on: j.posted_on }))}
          showScore
          empty="No matched roles crawled yet."
        />
      ) : liveLoading ? (
        <div className="card"><div className="loading">Fetching the full live listing from {e.ats}… (this hits their real job board)</div></div>
      ) : live?.error ? (
        <div className="card"><div className="empty">Couldn’t load the live listing: {live.error}</div></div>
      ) : (
        <>
          <p className="cap" style={{ margin: "0 0 10px" }}>
            Every open posting on their board — not filtered to your profile. Fetched live{live?.cached ? " (cached)" : ""}.
          </p>
          <JobTable
            rows={(live?.jobs || []).map((j) => ({ title: j.title, location: j.location, url: j.url, remote: j.remote }))}
            empty="No openings returned."
          />
        </>
      )}
    </>
  );
}

function Mini({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <div className="card tile">
      <div className="label">{label}</div>
      <div className="value" style={{ fontSize: 24 }}>{value}</div>
      <div className="sub">{sub}</div>
    </div>
  );
}

type Row = { title: string; location: string | null; url: string; remote: boolean; relevance?: number; posted_on?: string | null };

function JobTable({ rows, showScore, empty }: { rows: Row[]; showScore?: boolean; empty: string }) {
  if (rows.length === 0) return <div className="card"><div className="empty">{empty}</div></div>;
  return (
    <div className="card" style={{ padding: 0 }}>
      <table>
        <thead>
          <tr>
            {showScore && <th className="num">Score</th>}
            <th>Title</th><th>Location</th>{showScore && <th>Posted</th>}<th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {showScore && <td className="num"><span className="score">{(r.relevance ?? 0).toFixed(2)}</span></td>}
              <td style={{ fontWeight: 550 }}>
                {r.title}
                {r.remote && <span className="tag remote" style={{ marginLeft: 8 }}>remote</span>}
              </td>
              <td className="sub2">{r.location || "—"}</td>
              {showScore && <td className="sub2">{(r.posted_on || "").replace("Posted ", "")}</td>}
              <td><a className="btn" href={r.url} target="_blank" rel="noreferrer">Open ↗</a></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// What we know about working here on (or without) a visa: the employer's H-1B
// record and what its open postings say about sponsorship, citizenship and
// clearance.
function WorkAuthCard({ d }: { d: Company }) {
  const e = d.employer;
  const w = d.work_auth;
  const order = ["sponsors", "no_sponsorship", "citizens_only", "us_persons", "clearance"];
  const stated = order.filter((k) => w.signals[k]);
  const capExempt = ["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research"].includes(e.category);
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <h3>Work authorization</h3>
      <p className="cap">
        From the employer&apos;s H-1B filings (if imported) and what its {w.postings.toLocaleString()} open posting{w.postings === 1 ? "" : "s"} with
        a description say. Restrictions marked ✕ rule you out, based on your work-authorization answers.
      </p>
      <WorkAuth lca={e.lca} capExempt={capExempt} clearanceLab={e.clearance} />
      {!e.lca && <p className="sub2" style={{ margin: "0 0 8px" }}>No H-1B filings on record for this employer.</p>}
      {stated.length > 0 ? (
        <ul className="wa-tally">
          {stated.map((k) => {
            const out = w.excludes_you.includes(k);
            return (
              <li key={k} className={out ? "out" : k === "sponsors" ? "good" : ""}>
                <b>{w.signals[k].toLocaleString()}</b> of {w.postings.toLocaleString()} say: <b>{(out ? "✕ " : "") + SIGNAL_LABEL[k]}</b>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="sub2" style={{ margin: 0 }}>
          {w.postings ? "None of its open postings mention sponsorship, citizenship or clearance." : "No open postings have been read yet, so their requirements aren't known."}
        </p>
      )}
    </div>
  );
}
