"use client";
import { useEffect, useState } from "react";
import { USMap, MapPoint } from "../components/USMap";
import { CATEGORY_LABEL, CATEGORY_COLOR, getJSON } from "../lib";

export default function MapPage() {
  const [points, setPoints] = useState<MapPoint[]>([]);
  const [onlyVerified, setOnlyVerified] = useState(true);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    getJSON<MapPoint[]>(`/api/map?only_verified=${onlyVerified}`).then((d) => {
      setPoints(d); setLoading(false);
    });
  }, [onlyVerified]);

  const cats = ["higher_ed", "affiliated_nonprofit", "nonprofit_research", "gov_research"];

  return (
    <>
      <div className="head">
        <div>
          <h1>Map</h1>
          <p>Cap-exempt employers across the US. Filled dots have a live job board; click any to see its openings.</p>
        </div>
      </div>

      <div className="toolbar">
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
          Markers sit at each employer’s state center (spread apart for legibility), not their exact street address.
          Map data © OpenStreetMap contributors.
        </p>
      </div>
    </>
  );
}
