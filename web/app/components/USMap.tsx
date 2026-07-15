"use client";
import { useEffect, useRef } from "react";
import { CATEGORY_LABEL, STATE_CENTROID, jitter } from "../lib";
import "leaflet/dist/leaflet.css";

export type MapPoint = {
  slug: string; name: string; state: string; city: string | null;
  category: string; verified: boolean; clearance: boolean; lca: number | null; jobs: number;
};

// Resolve the CSS category color to a concrete hex for Leaflet SVG markers,
// which can't read CSS custom properties.
function catColor(cat: string): string {
  const map: Record<string, string> = {
    higher_ed: "--s1", affiliated_nonprofit: "--s2",
    nonprofit_research: "--s5", gov_research: "--s3", unknown: "--muted",
  };
  const v = getComputedStyle(document.documentElement).getPropertyValue(map[cat] || "--muted").trim();
  return v || "#2a78d6";
}

export function USMap({ points }: { points: MapPoint[] }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<any>(null);
  const layer = useRef<any>(null);

  useEffect(() => {
    let cancelled = false;
    import("leaflet").then((L) => {
      if (cancelled || !el.current) return;
      if (!map.current) {
        map.current = L.map(el.current, { scrollWheelZoom: false, attributionControl: true })
          .setView([39.5, -96], 4);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 12, minZoom: 3,
          attribution: '&copy; OpenStreetMap contributors',
        }).addTo(map.current);
        layer.current = L.layerGroup().addTo(map.current);
      }
      draw(L);
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    import("leaflet").then(draw);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [points]);

  function draw(L: any) {
    if (!layer.current) return;
    layer.current.clearLayers();
    // Verified drawn last so their larger markers sit on top.
    const ordered = [...points].sort((a, b) => Number(a.verified) - Number(b.verified));
    for (const p of ordered) {
      const c = STATE_CENTROID[p.state];
      if (!c) continue;
      const [dLat, dLng] = jitter(p.slug);
      const color = catColor(p.category);
      const m = L.circleMarker([c[0] + dLat, c[1] + dLng], {
        radius: p.verified ? 6 : 4,
        color: p.verified ? "#fff" : color,
        weight: p.verified ? 1.5 : 0,
        fillColor: color,
        fillOpacity: p.verified ? 0.95 : 0.55,
      });
      const loc = [p.city, p.state].filter(Boolean).join(", ");
      m.bindPopup(
        `<div style="font-weight:600;font-size:13px">${p.name}</div>` +
        `<div style="color:#666;font-size:12px;margin-top:2px">${loc} · ${CATEGORY_LABEL[p.category] || p.category}</div>` +
        `<div style="color:#666;font-size:12px;margin-top:4px">` +
        `${p.verified ? `${p.jobs} relevant openings` : "no live board yet"}` +
        `${p.lca ? ` · ${p.lca.toLocaleString()} LCA` : ""}${p.clearance ? " · clearance" : ""}</div>` +
        `<a href="/company/${p.slug}" style="display:inline-block;margin-top:6px;font-size:12px;font-weight:600;color:#2a78d6">View openings →</a>`
      );
      m.addTo(layer.current);
    }
  }

  return <div ref={el} style={{ height: 560, width: "100%", borderRadius: 10, overflow: "hidden" }} />;
}
