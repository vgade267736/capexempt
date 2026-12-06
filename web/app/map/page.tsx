"use client";
import { useEffect, useState } from "react";
import { USMap, MapPoint } from "../components/USMap";
import { CATEGORY_LABEL, CATEGORY_COLOR, CATEGORY_FILTERS, getJSON } from "../lib";

export default function MapPage() {
  const [points, setPoints] = useState<MapPoint[]>([]);
  const [onlyVerified, setOnlyVerified] = useState(true);
  const [category, setCategory] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const p = new URLSearchParams({ only_verified: String(onlyVerified), category });
    getJSON<MapPoint[]>(`/api/map?${p}`).then((d) => {
      setPoints(d); setLoading(false);
    });
  }, [onlyVerified, category]);

  const cats = ["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research", "cap_subject"];

  return (
    <>
      <div className="head">
        <div>
          <h1>Map</h1>
          <p>The companies you track across the US, colored by H-1B status where known. Large dots have a live job board. Click any dot to see its openings.</p>
        </div>
      </div>

      <div className="toolbar">
        <select aria-label="Filter by employer type" value={category} onChange={(e) => setCategory(e.target.value)}>
          {CATEGORY_FILTERS.map(([k, v]) => <option key={k || "all"} value={k}>{v}</option>)}
        </select>
        <label className="check">
          <input type="checkbox" checked={onlyVerified} onChange={(e) => setOnlyVerified(e.target.checked)} />
          Only employers with a live job board
        </label>
        <span className="sub2" style={{ marginLeft: "auto" }}>{points.length} plotted{loading ? " · loading…" : ""}</span>
      </div>

      <div className="card">
        <USMap points={points} />
        <div className="legend" style={{ marginTop: 16 }}>
          {cats.map((c) => (
            <span key={c}><span className="sw" style={{ background: CATEGORY_COLOR[c] }} /> {CATEGORY_LABEL[c]}</span>
          ))}
          <span style={{ marginLeft: "auto", color: "var(--muted)" }}>
            ● large = live board&nbsp;&nbsp;·&nbsp;&nbsp;● small = detected only
          </span>
        </div>
        <p className="cap" style={{ marginTop: 12 }}>
          Markers sit at each employer’s city (slightly spread so co-located schools don’t overlap), not their exact
          street address; a few without a matched city fall back to their state center. Scroll to zoom.
          Map data © OpenStreetMap contributors.
        </p>
      </div>
    </>
  );
}
