"use client";
import Link from "next/link";
import { WorkAuth } from "../components/WorkAuth";
import { JobPanel } from "../components/JobPanel";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  APP_STATUS_LABEL, APP_STATUS_TAG, CATEGORY_COLOR, RUNNING_STATUSES, getJSON, postJSON,
} from "../lib";
import { TailorPanel, TailorResult, scoreColor } from "../components/TailorPanel";
import { NetworkPanel } from "../components/NetworkPanel";

type Job = {
  id: number; title: string; employer: string; employer_slug: string; category: string;
  cap_exempt: boolean; location: string | null; remote: boolean; relevance: number;
  posted_on: string | null; posted_at: string | null; url: string; ats: string | null;
  clearance: boolean; lca: number | null; app_status: string | null; tags: string[]; pay: string | null;
  signals: string[]; excludes_you: string[];
  autofill: boolean;
};
type App = {
  job_id: number; title: string; employer: string; status: string; needs_review: number;
  updated_at: string | null;
};
type TailorState = "loading" | "error" | TailorResult;

const APPLIED = ["submitted", "interview", "offer"];
const UP_NEXT = ["queued", "tailored"];
const TOP_N = 5;
const LEVEL_LABEL: Record<string, string> = {
  intern: "Internship", entry: "Entry", mid: "Mid", senior: "Senior", staff: "Staff+", manager: "Manager",
};
const PAGE = 150;

// H-1B status is one filter among many: "All companies" for anyone, and the
// sponsor filters for people who need a visa.
const EMPLOYER_TYPES: [string, string][] = [
  ["", "All companies"],
  ["sponsors", "Sponsors H-1B"],
  ["cap_exempt", "Cap-exempt (no lottery)"],
];

function ago(iso: string | null, raw: string | null): string {
  if (!iso) return (raw || "").replace("Posted ", "");
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months === 1 ? "a month ago" : `${months} months ago`;
}

export default function Jobs() {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [apps, setApps] = useState<App[]>([]);
  const [submitMode, setSubmitMode] = useState<"review" | "auto">("review");
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [minScore, setMinScore] = useState(0.5);
  const [category, setCategory] = useState("");
  const [remote, setRemote] = useState(false);
  const [risky, setRisky] = useState(false);
  const [usOnly, setUsOnly] = useState(true);
  const [sort, setSort] = useState("relevance");
  const [view, setView] = useState<"cards" | "list">("cards");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [tailor, setTailor] = useState<Record<number, TailorState>>({});
  const [confirmTop, setConfirmTop] = useState(false);
  const [profiles, setProfiles] = useState<{ id: string; name: string; default: boolean }[]>([]);
  const [profile, setProfile] = useState("");
  const [levels, setLevels] = useState<string[]>([]);
  const [onboarded, setOnboarded] = useState<boolean | null>(null);
  const [prefsReady, setPrefsReady] = useState(false);
  const [autopilot, setAutopilot] = useState("");
  const [needsSponsor, setNeedsSponsor] = useState(false);
  const [hasBlocks, setHasBlocks] = useState(false);
  const [showOut, setShowOut] = useState(false);
  const [savedOnly, setSavedOnly] = useState(false);
  const [openJob, setOpenJob] = useState<number | null>(null);
  // Deep link: /jobs?job=<id> opens that job's panel.
  useEffect(() => {
    const id = Number(new URLSearchParams(window.location.search).get("job"));
    if (id) setOpenJob(id);
  }, []);
  const openPanel = useCallback((id: number) => {
    setOpenJob(id);
    window.history.replaceState(null, "", `/jobs?job=${id}`);
  }, []);
  const closePanel = useCallback(() => {
    setOpenJob(null);
    window.history.replaceState(null, "", "/jobs");
  }, []);
  const [defaults, setDefaults] = useState({ category: "", risky: false });
  useEffect(() => {
    getJSON<{ enabled: boolean; applied_today: number; daily_cap: number }>("/api/autopilot")
      .then((a) => setAutopilot(a.enabled ? `${a.applied_today}/${a.daily_cap} today` : "")).catch(() => {});
  }, []);

  // Start the filters from what onboarding saved (remote-only, levels).
  useEffect(() => {
    Promise.all([
      getJSON<{ preferences: Record<string, any>; onboarded: boolean; eligibility: { needs_sponsorship: boolean; blocks: string[] } }>("/api/candidate"),
      getJSON<{ id: string; name: string; default: boolean }[]>("/api/profiles"),
    ]).then(([c, ps]) => {
      setOnboarded(c.onboarded);
      const pr = c.preferences || {};
      if (pr.remote && pr.in_person === false && pr.hybrid === false) setRemote(true);
      if (Array.isArray(pr.levels) && pr.levels.length) setLevels(pr.levels);
      // Someone who needs a visa starts on sponsors only; citizens see
      // clearance-gated labs too.
      const el = c.eligibility || { needs_sponsorship: false, blocks: [] };
      const d = { category: el.needs_sponsorship ? "sponsors" : "", risky: !el.blocks.includes("US citizens only") };
      setNeedsSponsor(el.needs_sponsorship); setHasBlocks(el.blocks.length > 0); setDefaults(d); setCategory(d.category); setRisky(d.risky);
      setProfiles(ps);
      setProfile((ps.find((p) => p.default) || ps[0])?.id || "");
    }).catch(() => {}).finally(() => setPrefsReady(true));
  }, []);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);

  const loadJobs = useCallback(() => {
    const p = new URLSearchParams({
      q: debouncedQ, min_score: String(minScore), category,
      remote: String(remote), include_risky: String(risky), sort, limit: String(PAGE),
      us_only: String(usOnly), levels: levels.join(","), include_excluded: String(showOut), saved_only: String(savedOnly), ...(profile ? { profile } : {}),
    });
    return getJSON<Job[]>(`/api/jobs?${p}`).then((d) => { setJobs(d); setLoading(false); });
  }, [debouncedQ, minScore, category, remote, risky, sort, usOnly, levels, profile, showOut, savedOnly]);

  const loadApps = useCallback(
    () => getJSON<App[]>("/api/applications").then(setApps).catch(() => {}),
    [],
  );

  useEffect(() => {
    if (!prefsReady) return;
    setLoading(true); loadJobs().catch((e) => setErr(String(e.message || e)));
  }, [loadJobs, prefsReady]);
  useEffect(() => {
    loadApps();
    getJSON<{ submit_mode: "review" | "auto" }>("/api/settings").then((s) => setSubmitMode(s.submit_mode)).catch(() => {});
  }, [loadApps]);

  // While the agent is working, keep the rail and the cards' status current.
  const running = apps.some((a) => RUNNING_STATUSES.includes(a.status));
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => { loadApps(); loadJobs(); }, 3000);
    return () => clearInterval(t);
  }, [running, loadApps, loadJobs]);

  async function apply(id: number) {
    setErr("");
    const q = profile ? `?profile=${encodeURIComponent(profile)}` : "";
    try { await postJSON(`/api/autofill/${id}${q}`, {}); await Promise.all([loadApps(), loadJobs()]); }
    catch (e) { setErr((e as Error).message); }
  }

  async function pass(id: number) {
    setJobs((js) => js.filter((j) => j.id !== id));
    try { await postJSON(`/api/jobs/${id}/pass`, { hidden: true }); }
    catch (e) { setErr((e as Error).message); loadJobs(); }
  }

  function tailorJob(id: number) {
    setTailor((prev) => ({ ...prev, [id]: "loading" }));
    postJSON<TailorResult>(`/api/apply/${id}${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`, {})
      .then((r) => setTailor((prev) => ({ ...prev, [id]: r })))
      .catch(() => setTailor((prev) => ({ ...prev, [id]: "error" })));
  }

  const topEligible = useMemo(
    () => jobs.filter((j) => !j.app_status && j.autofill && !j.excludes_you.length).slice(0, TOP_N),
    [jobs],
  );

  async function applyTop() {
    setConfirmTop(false); setErr("");
    try {
      await postJSON("/api/autofill/batch", { job_ids: topEligible.map((j) => j.id), profile: profile || undefined });
      await Promise.all([loadApps(), loadJobs()]);
    } catch (e) { setErr((e as Error).message); }
  }

  const hasFilters = q || category !== defaults.category || remote || risky !== defaults.risky || !usOnly || levels.length || minScore !== 0.5 || showOut || savedOnly;

  return (
    <div className="jobs-layout">
      <section aria-labelledby="jobs-h">
        <div className="head" style={{ marginBottom: 16 }}>
          <div>
            <h1 id="jobs-h">Jobs</h1>
            <p>Open roles at the companies you track, ranked by how well they match your profile.{needsSponsor ? " Postings that rule you out (no sponsorship, citizens only) are hidden, based on your work-authorization answers." : ""}</p>
          </div>
        </div>

        <input
          type="text" className="jobs-search" aria-label="Search job titles"
          placeholder="Search by title or keyword…" value={q} onChange={(e) => setQ(e.target.value)}
        />

        <div className="chips" role="group" aria-label="Filters">
          {profiles.length > 1 && (
            <select className="chip" aria-label="Resume profile" value={profile} onChange={(e) => setProfile(e.target.value)}
              title="Which resume profile to match against and apply with">
              {profiles.map((p) => <option key={p.id} value={p.id}>Profile: {p.name}</option>)}
            </select>
          )}
          <div className="seg" role="radiogroup" aria-label="Employer type">
            {EMPLOYER_TYPES.map(([k, label]) => (
              <button key={k || "all"} type="button" role="radio" aria-checked={category === k}
                className={category === k ? "on" : ""} onClick={() => setCategory(k)}>{label}</button>
            ))}
          </div>
          <select className="chip" aria-label="Minimum match" value={minScore} onChange={(e) => setMinScore(Number(e.target.value))}>
            <option value={0.35}>Match ≥ 35%</option>
            <option value={0.5}>Match ≥ 50%</option>
            <option value={0.7}>Match ≥ 70%</option>
            <option value={0.9}>Match ≥ 90%</option>
          </select>
          <details className="chip-menu">
            <summary className={`chip${levels.length ? " on" : ""}`}>
              Level{levels.length ? `: ${levels.map((l) => LEVEL_LABEL[l]).join(", ")}` : ""}
            </summary>
            <div className="chip-pop" role="group" aria-label="Job level">
              {Object.entries(LEVEL_LABEL).map(([k, label]) => (
                <label className="check" key={k}>
                  <input type="checkbox" checked={levels.includes(k)}
                    onChange={() => setLevels(levels.includes(k) ? levels.filter((x) => x !== k) : [...levels, k])} /> {label}
                </label>
              ))}
            </div>
          </details>
          <button type="button" className={`chip${usOnly ? " on" : ""}`} aria-pressed={usOnly} onClick={() => setUsOnly(!usOnly)}
            title="Hide postings located outside the US">US only</button>
          <button type="button" className={`chip${remote ? " on" : ""}`} aria-pressed={remote} onClick={() => setRemote(!remote)}>Remote</button>
          <button type="button" className={`chip${risky ? " on" : ""}`} aria-pressed={risky} onClick={() => setRisky(!risky)}
            title="Include labs whose roles need a security clearance (usually US citizens only)">Clearance-gated</button>
          <button type="button" className={`chip${savedOnly ? " on" : ""}`} aria-pressed={savedOnly} onClick={() => setSavedOnly(!savedOnly)}
            title="Only the jobs you saved (other filters don't apply)">Saved</button>
          {hasBlocks && (
            <button type="button" className={`chip${showOut ? " on" : ""}`} aria-pressed={showOut} onClick={() => setShowOut(!showOut)}
              title="Also show postings whose stated restrictions (no sponsorship, citizens only, clearance) rule you out; they're marked ✕">Show ruled-out</button>
          )}
          {hasFilters && (
            <button type="button" className="chip-clear" onClick={() => { setQ(""); setCategory(defaults.category); setRemote(false); setRisky(defaults.risky); setUsOnly(true); setLevels([]); setMinScore(0.5); setShowOut(false); setSavedOnly(false); }}>
              Clear all
            </button>
          )}
        </div>

        <div className="jobs-bar">
          <span className="sub2">{loading ? "Loading…" : jobs.length >= PAGE ? `Top ${PAGE} matches` : `${jobs.length} jobs`}</span>
          <label className="sort">
            <span>Sort:</span>
            <select aria-label="Sort order" value={sort} onChange={(e) => setSort(e.target.value)}>
              <option value="relevance">Best match</option>
              <option value="recent">Newest</option>
            </select>
          </label>
          <div className="seg small" role="radiogroup" aria-label="View">
            <button type="button" role="radio" aria-checked={view === "cards"} className={view === "cards" ? "on" : ""} onClick={() => setView("cards")}>Cards</button>
            <button type="button" role="radio" aria-checked={view === "list"} className={view === "list" ? "on" : ""} onClick={() => setView("list")}>List</button>
          </div>
          {confirmTop ? (
            <span className="confirm">
              <button className="btn primary" onClick={applyTop}>
                Autofill {topEligible.length}{submitMode === "auto" ? " (auto-submit on)" : ""}
              </button>
              <button className="btn" onClick={() => setConfirmTop(false)}>Cancel</button>
            </span>
          ) : (
            <button className="btn primary" disabled={topEligible.length === 0} onClick={() => setConfirmTop(true)}
              title={topEligible.length ? topEligible.map((j) => `${j.title} @ ${j.employer}`).join("\n") : "No jobs here can be autofilled"}>
              Apply to the top {Math.min(TOP_N, topEligible.length) || TOP_N}
            </button>
          )}
        </div>

        {err && <div className="banner" role="alert">{err}</div>}
        {onboarded === false && (
          <div className="banner info">
            Finish <Link className="link" href="/onboarding">setup</Link> so matching uses your target roles and work
            authorization, and the agent knows how you want to apply.
          </div>
        )}

        {!loading && jobs.length === 0 ? (
          <div className="card"><EmptyState category={category} /></div>
        ) : view === "cards" ? (
          <div className="job-grid">
            {jobs.map((j) => (
              <JobCard key={j.id} j={j} tailor={tailor[j.id]} onApply={() => apply(j.id)} onOpen={() => openPanel(j.id)}
                onPass={() => pass(j.id)} onTailor={() => tailorJob(j.id)} profile={profile || undefined} />
            ))}
          </div>
        ) : (
          <JobList jobs={jobs} onApply={apply} onPass={pass} onOpen={openPanel} />
        )}
      </section>

      {openJob !== null && (
        <JobPanel jobId={openJob} onClose={closePanel} onApply={apply} onChanged={() => { loadJobs().catch(() => {}); }} />
      )}

      <ApplyRail apps={apps} submitMode={submitMode} autopilot={autopilot} />
    </div>
  );
}

function EmptyState({ category }: { category: string }) {
  if (category === "sponsors" || category === "cap_exempt") {
    return (
      <div className="empty">
        No {category === "cap_exempt" ? "cap-exempt" : "H-1B sponsor"} jobs match. H-1B data comes from the Department
        of Labor import (<code>jobsmith import-lca</code>); try <b>All companies</b>, or lower the minimum match.
      </div>
    );
  }
  return (
    <div className="empty">
      No jobs match. Lower the minimum match, or <Link className="link" href="/employers">add companies</Link> you want to work at.
    </div>
  );
}

function MatchRing({ score }: { score: number }) {
  const pct = Math.round(score * 100);
  const r = 22, c = 2 * Math.PI * r;
  return (
    <div className="ring" role="img" aria-label={`${pct}% match`}>
      <svg width="58" height="58" viewBox="0 0 58 58" aria-hidden="true">
        <circle cx="29" cy="29" r={r} fill="none" stroke="var(--line)" strokeWidth="4" />
        <circle cx="29" cy="29" r={r} fill="none" stroke={scoreColor(score)} strokeWidth="4" strokeLinecap="round"
          strokeDasharray={`${(c * pct) / 100} ${c}`} transform="rotate(-90 29 29)" />
      </svg>
      <span className="ring-val">{pct}%<small>match</small></span>
    </div>
  );
}

function Monogram({ name, category }: { name: string; category: string }) {
  const letters = name.replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return (
    <span className="mono" aria-hidden="true"
      style={{ background: `color-mix(in srgb, ${CATEGORY_COLOR[category] || "var(--muted)"} 18%, var(--surface))`, color: CATEGORY_COLOR[category] || "var(--ink-2)" }}>
      {letters || "?"}
    </span>
  );
}

function ApplyButton({ j, onApply }: { j: Job; onApply: () => void }) {
  if (!j.app_status && j.excludes_you.length) {
    // The agent refuses these (autofill.prepare); say so instead of offering it.
    return (
      <a className="btn" href={j.url} target="_blank" rel="noreferrer"
        title="This posting's stated restrictions rule you out, based on your work-authorization answers, so the agent won't apply. Opens the posting.">
        Rules you out ↗
      </a>
    );
  }
  if (j.app_status) {
    return (
      <Link className="btn" href={`/queue/${j.id}`}>
        {RUNNING_STATUSES.includes(j.app_status) && <span className="spinner" />}
        {APP_STATUS_LABEL[j.app_status] || j.app_status}
      </Link>
    );
  }
  if (!j.autofill) {
    return (
      <a className="btn" href={j.url} target="_blank" rel="noreferrer"
        title={`${j.ats} needs a candidate account. Set up the application inbox and a job-site password in Settings to let the agent create one. Opens the posting.`}>
        Apply on site ↗
      </a>
    );
  }
  return <button className="btn primary" onClick={onApply}>Apply now</button>;
}

function JobCard({ j, tailor, onApply, onPass, onTailor, onOpen, profile }: {
  j: Job; tailor?: TailorState; onApply: () => void; onPass: () => void; onTailor: () => void; onOpen: () => void; profile?: string;
}) {
  const [network, setNetwork] = useState(false);
  return (
    <article className="job-card" aria-labelledby={`job-${j.id}`}
      style={{ ["--tint" as string]: CATEGORY_COLOR[j.category] || "var(--muted)" }}>
      <div className="job-top">
        <div className="job-meta">
          <div className="job-meta-line">
            <span className="job-loc">{j.location || "Location not listed"}</span>
          </div>
          <div className="job-meta-line">
            {j.remote && <span className="tag remote">Remote</span>}
            {j.pay && <span className="job-pay">{j.pay} /yr</span>}
            <span className="sub2">{ago(j.posted_at, j.posted_on)}</span>
          </div>
        </div>
        <MatchRing score={j.relevance} />
      </div>

      <h2 className="job-title" id={`job-${j.id}`}>
        {/* Opens the details panel; a real link, so it can open in a new tab. */}
        <a href={`/jobs?job=${j.id}`} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); onOpen(); }}>{j.title}</a>
      </h2>

      <WorkAuth signals={j.signals} excludesYou={j.excludes_you} lca={j.lca} capExempt={j.cap_exempt} clearanceLab={j.clearance} />
      {j.tags.length > 0 && (
        <div className="job-tags">
          {j.tags.map((t) => <span className="tag" key={t}>{t}</span>)}
        </div>
      )}

      <div className="job-links">
        <button type="button" className="linkish" onClick={onTailor} disabled={tailor === "loading"}>
          {tailor === "loading" ? <><span className="spinner" />Tailoring…</> : "Tailor resume"}
        </button>
        <button type="button" className="linkish" onClick={() => setNetwork(!network)} aria-expanded={network}>
          {network ? "Hide networking" : "Network"}
        </button>
        <button type="button" className="linkish" onClick={onOpen}>Details</button>
        <a className="linkish" href={j.url} target="_blank" rel="noreferrer">Posting ↗</a>
      </div>

      {network && <NetworkPanel jobId={j.id} profile={profile} />}
      {tailor && tailor !== "loading" && <div style={{ marginTop: 10 }}><TailorPanel result={tailor} /></div>}

      <footer className="job-foot">
        <Link href={`/company/${j.employer_slug}`} className="job-emp">
          <Monogram name={j.employer} category={j.category} />
          <span>
            <span className="job-emp-name">{j.employer}</span>
            <span className="sub2">{[j.lca ? `${j.lca.toLocaleString()} H-1B filings` : "", j.ats || ""].filter(Boolean).join(" · ")}</span>
          </span>
        </Link>
        <div className="job-actions">
          {!j.app_status && <button className="btn" onClick={onPass} aria-label={`Pass on ${j.title}`}>Pass</button>}
          <ApplyButton j={j} onApply={onApply} />
        </div>
      </footer>
    </article>
  );
}

function JobList({ jobs, onApply, onPass, onOpen }: { jobs: Job[]; onApply: (id: number) => void; onPass: (id: number) => void; onOpen: (id: number) => void }) {
  return (
    <div className="card" style={{ padding: 0 }}>
      <table>
        <thead>
          <tr><th className="num">Match</th><th>Title</th><th>Employer</th><th>Location</th><th>Posted</th><th><span className="sr-only">Actions</span></th></tr>
        </thead>
        <tbody>
          {jobs.map((j) => (
            <tr key={j.id}>
              <td className="num"><span className="score">{Math.round(j.relevance * 100)}%</span></td>
              <td>
                <a href={`/jobs?job=${j.id}`} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); onOpen(j.id); }} style={{ fontWeight: 550 }}>{j.title}</a>
                <div className="sub2">{j.tags.join(" · ")}</div>
              </td>
              <td>
                <Link href={`/company/${j.employer_slug}`} className="link">{j.employer}</Link>
                <WorkAuth compact signals={j.signals} excludesYou={j.excludes_you} lca={j.lca} capExempt={j.cap_exempt} clearanceLab={j.clearance} />
              </td>
              <td className="sub2">{j.location || "—"}{j.remote ? " · remote" : ""}</td>
              <td className="sub2">{ago(j.posted_at, j.posted_on)}</td>
              <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                {!j.app_status && <button className="btn" onClick={() => onPass(j.id)} aria-label={`Pass on ${j.title}`}>Pass</button>}{" "}
                <ApplyButton j={j} onApply={() => onApply(j.id)} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ApplyRail({ apps, submitMode, autopilot }: { apps: App[]; submitMode: "review" | "auto"; autopilot: string }) {
  const applied = apps.filter((a) => APPLIED.includes(a.status));
  const inProgress = apps.filter((a) => !APPLIED.includes(a.status) && !UP_NEXT.includes(a.status) && !["rejected", "withdrawn"].includes(a.status));
  const upNext = apps.filter((a) => UP_NEXT.includes(a.status));

  return (
    <aside className="rail" aria-label="Your applications">
      <h2 className="rail-h">Your applications</h2>
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: -8 }}>
        <Link href="/settings" className="mode-pill" style={{ marginTop: 0 }} title="Change in Settings">
          {submitMode === "auto" ? "Auto-submit when confident" : "Review before I submit"}
        </Link>
        <Link href="/settings" className="mode-pill" style={{ marginTop: 0 }} title="Autopilot settings">
          {autopilot ? `Autopilot on · ${autopilot}` : "Autopilot off"}
        </Link>
      </div>

      <div className="rail-sec">
        <div className="rail-label"><span>Applied</span><span>{applied.length}</span></div>
        {applied.length === 0 ? <p className="sub2">Nothing submitted yet.</p> : (
          <div className="rail-monos">
            {applied.slice(0, 10).map((a) => (
              <Link key={a.job_id} href={`/queue/${a.job_id}`} title={`${a.title} — ${a.employer} (${APP_STATUS_LABEL[a.status]})`}>
                <Monogram name={a.employer} category="" />
              </Link>
            ))}
            {applied.length > 10 && <span className="sub2">+{applied.length - 10}</span>}
          </div>
        )}
      </div>

      <div className="rail-sec">
        <div className="rail-label">
          <span>In progress</span>
          {inProgress.length > 0 && <Link className="btn primary small" href="/queue">Review all</Link>}
        </div>
        {inProgress.length === 0 ? <p className="sub2">Hit <b>Apply now</b> on a job and the agent fills the form here.</p> : (
          <ul className="rail-list">
            {inProgress.slice(0, 8).map((a) => (
              <li key={a.job_id}>
                <Link href={`/queue/${a.job_id}`}>
                  <Monogram name={a.employer} category="" />
                  <span className="rail-item">
                    <span className="rail-title">{a.title}</span>
                    <span className="sub2">{a.employer}</span>
                  </span>
                  <span className={`rail-status ${APP_STATUS_TAG[a.status] || ""}`}>
                    {RUNNING_STATUSES.includes(a.status) && <span className="spinner" />}
                    {a.status === "filled" ? "Ready to review" : APP_STATUS_LABEL[a.status] || a.status}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="rail-sec">
        <div className="rail-label"><span>Up next</span><span>{upNext.length}</span></div>
        {upNext.length === 0 ? <p className="sub2">Resumes you tailor without applying wait here.</p> : (
          <ul className="rail-list">
            {upNext.slice(0, 6).map((a) => (
              <li key={a.job_id}>
                <Link href={`/queue/${a.job_id}`}>
                  <Monogram name={a.employer} category="" />
                  <span className="rail-item">
                    <span className="rail-title">{a.title}</span>
                    <span className="sub2">{a.employer}</span>
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </aside>
  );
}
