"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { BarChart, Histogram } from "./components/Charts";
import { CATEGORY_LABEL, CATEGORY_COLOR, getJSON, fmt } from "./lib";

type Overview = {
  kpis: { employers: number; crawlable: number; jobs: number; surfaced: number; disqualified: number; applications: number };
  by_category: { category: string; employers: number; sponsors: number; verified: number; jobs: number }[];
  by_ats: { ats: string; count: number; verified: number; has_connector: boolean }[];
  relevance: { bucket: string; lo: number; hi: number; count: number }[];
  top_employers: { slug: string; name: string; jobs: number; category: string }[];
};

export default function Dashboard() {
  const [d, setD] = useState<Overview | null>(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    getJSON<Overview>("/api/overview").then(setD).catch((e) => setErr(String(e)));
  }, []);

  if (err) return <div className="loading">Couldn’t load data: {err}</div>;
  if (!d) return <div className="loading">Loading…</div>;

  const k = d.kpis;
  const catBars = d.by_category.map((c) => ({
    name: CATEGORY_LABEL[c.category] || c.category,
    value: c.jobs,
    color: CATEGORY_COLOR[c.category],
    hint: `${CATEGORY_LABEL[c.category]}: ${c.jobs} jobs from ${c.verified}/${c.employers} crawlable employers`,
  }));
  const atsBars = d.by_ats.slice(0, 10).map((a) => ({
    name: a.ats,
    value: a.count,
    color: a.has_connector ? "var(--s1)" : "var(--muted)",
    hint: `${a.ats}: ${a.count} employers${a.has_connector ? ` (connector built, ${a.verified} live)` : " (detected, connector not built yet)"}`,
  }));

  return (
    <>
      <div className="head">
        <div>
          <h1>Overview</h1>
          <p>The companies you track, their open roles, and what’s worth applying to.</p>
        </div>
      </div>

      <div className="grid cards-4">
        <Tile label="Companies tracked" value={fmt(k.employers)} sub={`${fmt(k.crawlable)} with a live job board`} sw="var(--s1)" />
        <Tile label="Jobs crawled" value={fmt(k.jobs)} sub={`${fmt(k.disqualified)} ruled out by your work authorization`} sw="var(--s2)" />
        <Tile label="Relevant & open" value={fmt(k.surfaced)} sub="match your profile" sw="var(--s5)" hero />
        <Tile label="In apply queue" value={fmt(k.applications)} sub="tailored & tracked" sw="var(--s3)" />
      </div>

      <div className="grid cards-2" style={{ marginTop: 14 }}>
        <div className="card">
          <h3>Open jobs by H-1B status</h3>
          <p className="cap">For visa seekers, from the optional H-1B data import: cap-exempt employers (four kinds) skip the lottery, cap-subject sponsors go through it. Companies you add yourself show as having no H-1B classification.</p>
          <BarChart data={catBars} />
        </div>
        <div className="card">
          <h3>Employers by ATS platform</h3>
          <p className="cap">Blue = connector built and crawling. Grey = detected, connector not written yet.</p>
          <BarChart data={atsBars} unit="" />
          <div className="legend">
            <span><span className="sw" style={{ background: "var(--s1)" }} /> connector built</span>
            <span><span className="sw" style={{ background: "var(--muted)" }} /> detected only</span>
          </div>
        </div>
      </div>

      <div className="grid cards-2" style={{ marginTop: 14 }}>
        <div className="card">
          <h3>Relevance distribution</h3>
          <p className="cap">Score of surfaced jobs. Higher = closer title/skill match to your profile.</p>
          <Histogram data={d.relevance} />
        </div>
        <div className="card">
          <h3>Top employers by open relevant roles</h3>
          <p className="cap">Where the relevant jobs actually are right now.</p>
          <div className="bars">
            {d.top_employers.map((e) => (
              <div className="bar-row" key={e.slug}>
                <span className="name">{e.name}</span>
                <div className="bar-track">
                  <div className="bar-fill" style={{
                    width: `${(e.jobs / Math.max(1, ...d.top_employers.map((x) => x.jobs))) * 100}%`,
                    background: CATEGORY_COLOR[e.category] || "var(--s1)",
                  }} />
                </div>
                <span className="val">{e.jobs}</span>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div style={{ marginTop: 18 }}>
        <Link href="/jobs" className="btn primary">Browse the job feed →</Link>
      </div>
    </>
  );
}

function Tile({ label, value, sub, sw, hero }: { label: string; value: string; sub: string; sw: string; hero?: boolean }) {
  return (
    <div className="card tile">
      <div className="label"><span className="swatch" style={{ background: sw }} />{label}</div>
      <div className="value" style={hero ? { color: "var(--ink)" } : {}}>{value}</div>
      <div className="sub">{sub}</div>
    </div>
  );
}
