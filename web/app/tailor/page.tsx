"use client";
import { useState } from "react";
import { postJSON } from "../lib";

type Bullet = { fact_id: string; rephrased: string; role_id: string; generated: boolean };
type AtsMatch = { score: number | null; matched: string[]; missing: string[]; note: string };
type Result = {
  token: string;
  title: string;
  company: string;
  resume_url: string;
  bullet_list: Bullet[];
  headline: string;
  summary: string;
  skills_ordered: string[];
  ats: string | null;
  ats_match: AtsMatch;
  warnings: string[];
  using_example_profile: boolean;
  mode: "grounded" | "invent";
  generated_count: number;
};

// The platforms tailor.ATS_NOTES has specific parser advice for; anything else
// falls back to the generic note server-side.
const ATS = ["", "workday", "greenhouse", "lever", "smartrecruiters", "oracle", "icims", "cornerstone"];

export default function TailorPage() {
  const [title, setTitle] = useState("");
  const [company, setCompany] = useState("");
  const [ats, setAts] = useState("");
  const [mode, setMode] = useState<"grounded" | "invent">("grounded");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [res, setRes] = useState<Result | null>(null);

  async function run() {
    setBusy(true); setErr(""); setRes(null);
    try {
      setRes(await postJSON<Result>("/api/tailor", { title, company, ats, description, mode }));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Tailoring failed.");
    } finally {
      setBusy(false);
    }
  }

  const score = res?.ats_match?.score;

  return (
    <>
      <div className="head">
        <div>
          <h1>Tailor to a job description</h1>
          <p>
            Paste any posting — a referral, a LinkedIn listing, an employer we don’t crawl — and
            get a resume built from your fact bank against it. Same truthfulness rule as one-click
            apply: every bullet traces to a fact you already recorded.
          </p>
        </div>
      </div>

      <div className="card">
        <div className="field-grid">
          <label className="field">
            <span>Job title</span>
            <input
              type="text" value={title} onChange={(e) => setTitle(e.target.value)}
              placeholder="Research Data Engineer"
            />
          </label>
          <label className="field">
            <span>Company (optional)</span>
            <input
              type="text" value={company} onChange={(e) => setCompany(e.target.value)}
              placeholder="University of Rochester"
            />
          </label>
          <label className="field">
            <span>ATS (optional)</span>
            <select aria-label="Applicant tracking system" value={ats} onChange={(e) => setAts(e.target.value)}>
              {ATS.map((a) => <option key={a} value={a}>{a || "Not sure"}</option>)}
            </select>
          </label>
        </div>

        <label className="field" style={{ marginTop: 12 }}>
          <span>Job description</span>
          <textarea
            rows={14} value={description} onChange={(e) => setDescription(e.target.value)}
            placeholder="Paste the full posting here — responsibilities, required skills, qualifications."
          />
        </label>

        <fieldset className="field" style={{ marginTop: 14, border: "none", padding: 0, margin: 0 }}>
          <span style={{ fontSize: 11, color: "var(--muted)", fontWeight: 600, textTransform: "uppercase", letterSpacing: ".04em" }}>
            How to fill gaps
          </span>
          <div style={{ display: "flex", flexDirection: "column", gap: 8, marginTop: 6 }}>
            <label style={{ display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer" }}>
              <input type="radio" name="mode" checked={mode === "grounded"} onChange={() => setMode("grounded")} style={{ marginTop: 3 }} />
              <span>
                <b>Grounded</b> — only your real experience, reworded to match the posting. Nothing invented.
              </span>
            </label>
            <label style={{ display: "flex", gap: 8, alignItems: "flex-start", cursor: "pointer" }}>
              <input type="radio" name="mode" checked={mode === "invent"} onChange={() => setMode("invent")} style={{ marginTop: 3 }} />
              <span>
                <b>JD-driven</b> — also generate new bullets for requirements you haven’t documented.{" "}
                <span className="tag warn">unverified</span> These are <b>not backed by your fact bank</b> — review, edit, or delete each before sending.
              </span>
            </label>
          </div>
        </fieldset>

        <div className="toolbar" style={{ marginTop: 14 }}>
          <button className="btn primary" onClick={run} disabled={busy || !description.trim()}>
            {busy ? "Tailoring…" : "Tailor resume"}
          </button>
          <span className="sub2">{description.trim().length.toLocaleString()} characters</span>
        </div>

        {busy && (
          <div className="banner info" style={{ marginTop: 12 }}>
            Running one model call and rendering the PDF — this usually takes 30 seconds to two
            minutes depending on the model set in Settings. Leave this tab open.
          </div>
        )}
        {err && <div className="banner" style={{ marginTop: 12 }}>{err}</div>}
      </div>

      {res && (
        <>
          <div className="card" style={{ marginTop: 14 }}>
            <div className="toolbar" style={{ marginBottom: 12 }}>
              <a className="btn primary" href={res.resume_url} target="_blank" rel="noreferrer">
                Download PDF ↗
              </a>
              {score != null && (
                <span className={`tag ${score >= 0.5 ? "ok" : "warn"}`}>
                  ATS keyword match {Math.round(score * 100)}%
                </span>
              )}
              {res.using_example_profile && (
                <span className="tag warn">Using the example profile — edit yours on Resume</span>
              )}
            </div>

            {res.headline && <h3 style={{ margin: "0 0 4px" }}>{res.headline}</h3>}
            {res.summary && <p className="cap" style={{ marginBottom: 14 }}>{res.summary}</p>}

            {res.skills_ordered.length > 0 && (
              <>
                <h3>Skills, reordered for this posting</h3>
                <p className="cap" style={{ marginTop: 6 }}>{res.skills_ordered.join(", ")}</p>
              </>
            )}

            {res.generated_count > 0 && (
              <div className="banner" style={{ marginBottom: 12 }}>
                <b>{res.generated_count} bullet(s) were generated from the job description</b> and are{" "}
                <b>not backed by your fact bank</b>. They’re marked below. Confirm each is true — or
                remove it — before you send this resume. To make them permanent and reusable, add
                the real experience on the <a href="/resume">Resume</a> page.
              </div>
            )}
            <h3>Selected bullets ({res.bullet_list.length})</h3>
            <ul style={{ margin: "8px 0 0", paddingLeft: 18 }}>
              {res.bullet_list.map((b, i) => (
                <li key={`${b.fact_id}-${i}`} style={{ marginBottom: 6 }}>
                  {b.generated && <span className="tag warn" style={{ marginRight: 6 }}>unverified</span>}
                  {b.rephrased}{" "}
                  <span className="sub2">({b.generated ? "generated" : b.fact_id})</span>
                </li>
              ))}
            </ul>

            {res.warnings.length > 0 && (
              <div className="banner" style={{ marginTop: 14 }}>
                <b>Truthfulness guard:</b>
                <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                  {res.warnings.map((w, i) => <li key={i}>{w}</li>)}
                </ul>
              </div>
            )}
          </div>

          <div className="card" style={{ marginTop: 14 }}>
            <h3>ATS keyword coverage</h3>
            <p className="cap">{res.ats_match.note}</p>
            <div className="field-grid">
              <div>
                <span className="sub2">Matched ({res.ats_match.matched.length})</span>
                <p style={{ margin: "6px 0 0" }}>
                  {res.ats_match.matched.length ? res.ats_match.matched.join(", ") : "—"}
                </p>
              </div>
              <div>
                <span className="sub2">Missing ({res.ats_match.missing.length})</span>
                <p style={{ margin: "6px 0 0" }}>
                  {res.ats_match.missing.length ? res.ats_match.missing.join(", ") : "—"}
                </p>
              </div>
            </div>
            <p className="cap" style={{ marginTop: 12, marginBottom: 0 }}>
              Missing terms are the posting’s wording that your fact bank doesn’t back up. Add them
              on the Resume page only if you genuinely have them — they’re deliberately not invented
              here.
            </p>
          </div>
        </>
      )}
    </>
  );
}
