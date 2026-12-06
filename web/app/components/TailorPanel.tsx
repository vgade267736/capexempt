// Tailored-resume result for one job: headline, ATS keyword match, warnings.
export type TailorResult = {
  job_id: number; apply_url: string; resume_url: string; headline: string; summary: string;
  bullets: { fact_id: string; rephrased: string; role_id: string }[];
  skills_ordered: string[];
  ats: string | null;
  ats_match: { score: number | null; matched: string[]; missing: string[]; note: string };
  warnings: string[];
  using_example_profile: boolean;
};

export function scoreColor(score: number): string {
  if (score >= 0.7) return "var(--good)";
  if (score >= 0.4) return "var(--warning)";
  return "var(--serious)";
}

export function TailorPanel({ result }: { result: "error" | TailorResult }) {
  if (result === "error") {
    return (
      <div className="card">
        <div className="empty">Couldn&rsquo;t tailor a resume — the backend LLM endpoint may be unreachable or missing an API key. Try again shortly.</div>
      </div>
    );
  }
  const score = result.ats_match?.score ?? null;
  const pct = score == null ? null : Math.round(score * 100);
  return (
    <div className="card">
      {result.using_example_profile && (
        <div className="banner">Tailored against the example profile — import/save your résumé on the Resume page for a real match.</div>
      )}
      <h3>{result.headline}</h3>
      <p className="cap" style={{ marginBottom: 12 }}>{result.summary}</p>

      {pct == null ? (
        <p className="sub2">ATS match not scored (no job description to compare against).</p>
      ) : (
        <div className="bar-row" style={{ gridTemplateColumns: "110px 1fr 48px", maxWidth: 480 }}>
          <span className="name">ATS match</span>
          <div className="bar-track"><div className="bar-fill" style={{ width: `${pct}%`, background: scoreColor(score!) }} /></div>
          <span className="val">{pct}%</span>
        </div>
      )}
      {(result.ats || result.ats_match?.note) && (
        <p className="sub2" style={{ marginTop: 8 }}>
          {result.ats ? `Platform: ${result.ats}` : ""}{result.ats && result.ats_match?.note ? " — " : ""}{result.ats_match?.note || ""}
        </p>
      )}

      <div style={{ display: "flex", gap: 24, flexWrap: "wrap", marginTop: 12 }}>
        <div>
          <div className="sub2" style={{ marginBottom: 6 }}>Matched keywords</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxWidth: 340 }}>
            {(result.ats_match?.matched || []).map((k) => <span className="tag ok" key={k}>{k}</span>)}
            {(result.ats_match?.matched || []).length === 0 && <span className="sub2">—</span>}
          </div>
        </div>
        <div>
          <div className="sub2" style={{ marginBottom: 6 }}>Missing keywords</div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, maxWidth: 340 }}>
            {(result.ats_match?.missing || []).map((k) => <span className="tag warn" key={k}>{k}</span>)}
            {(result.ats_match?.missing || []).length === 0 && <span className="sub2">—</span>}
          </div>
        </div>
      </div>

      {!!result.warnings?.length && (
        <ul className="ev" style={{ marginTop: 10 }}>
          {result.warnings.map((w, i) => <li key={i} style={{ color: "var(--serious)" }}>⚠ {w}</li>)}
        </ul>
      )}

      <div className="toolbar" style={{ marginTop: 14, marginBottom: 0 }}>
        <a className="btn" href={result.resume_url} target="_blank" rel="noreferrer">Resume PDF ↗</a>
        <a className="btn primary" href={result.apply_url} target="_blank" rel="noreferrer">Apply ↗</a>
      </div>
    </div>
  );
}
