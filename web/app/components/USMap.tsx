"use client";
import { useEffect, useRef, useState } from "react";
import { CATEGORY_LABEL, STATE_CENTROID, jitter } from "../lib";
import "leaflet/dist/leaflet.css";
import "leaflet.markercluster/dist/MarkerCluster.css";
import "leaflet.markercluster/dist/MarkerCluster.Default.css";

export type MapPoint = {
  slug: string; name: string; state: string; city: string | null;
  lat: number | null; lng: number | null;
  category: string; verified: boolean; clearance: boolean; lca: number | null; jobs: number;
};

// The markercluster plugin is a UMD bundle that augments a global `L`; an ESM
// dynamic import creates no such global, so we import Leaflet, expose it on
// window as the plugin expects, then load the plugin against it. Returns the
// (now cluster-enabled) Leaflet instance.
let _leaflet: any = null;
async function loadLeaflet(): Promise<any> {
  if (_leaflet) return _leaflet;
  const mod: any = await import("leaflet");
  const L = mod.default ?? mod;
  (window as any).L = L;
  await import("leaflet.markercluster");
  _leaflet = L;
  return L;
}

// Resolve the CSS category color to a concrete hex for Leaflet SVG markers,
// which can't read CSS custom properties.
function catColor(cat: string): string {
  const map: Record<string, string> = {
    higher_ed: "--s1", affiliated_nonprofit: "--s2",
    nonprofit_research: "--s5", gov_research: "--s3", cap_subject: "--s8", unknown: "--muted",
  };
  const v = getComputedStyle(document.documentElement).getPropertyValue(map[cat] || "--muted").trim();
  return v || "#2a78d6";
}

export function USMap({ points }: { points: MapPoint[] }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<any>(null);
  const layer = useRef<any>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    loadLeaflet().catch(() => { if (!cancelled) setFailed(true); return null; }).then((L) => {
      if (!L) return;
      if (cancelled || !el.current) return;
      if (!map.current) {
        map.current = L.map(el.current, { scrollWheelZoom: true, attributionControl: true })
          .setView([39.5, -96], 4);
        L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 18, minZoom: 3,
          attribution: '&copy; OpenStreetMap contributors',
        }).addTo(map.current);
        // Cluster the ~2,400 markers into count bubbles that split apart as you
        // zoom; below city zoom they resolve to individual employers.
        layer.current = (L as any).markerClusterGroup({
          showCoverageOnHover: false,
          maxClusterRadius: 50,
          disableClusteringAtZoom: 11,
          spiderfyOnMaxZoom: true,
          chunkedLoading: true,
        }).addTo(map.current);
      }
      draw(L);
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    loadLeaflet().then(draw).catch(() => setFailed(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [points]);

  function draw(L: any) {
    if (!layer.current) return;
    layer.current.clearLayers();
    // Verified drawn last so their larger markers sit on top.
    const ordered = [...points].sort((a, b) => Number(a.verified) - Number(b.verified));
    for (const p of ordered) {
      // Real city coordinates when we have them; otherwise fall back to the
      // state centroid. Either way apply a deterministic offset: a tiny one on
      // real coords so co-located employers (every "New York, NY" school lands
      // on one point) fan into a separable cluster instead of hiding under each
      // other, and a state-wide one on the fallback.
      let lat: number, lng: number;
      if (p.lat != null && p.lng != null) {
        const [dLat, dLng] = jitter(p.slug, 0.03);
        [lat, lng] = [p.lat + dLat, p.lng + dLng];
      } else {
        const c = STATE_CENTROID[p.state];
        if (!c) continue;
        const [dLat, dLng] = jitter(p.slug);
        [lat, lng] = [c[0] + dLat, c[1] + dLng];
      }
      const color = catColor(p.category);
      const m = L.circleMarker([lat, lng], {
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

  // Leaflet is code-split, so a failed chunk fetch (a dev-server restart leaves
  // an open tab holding a stale webpack manifest; in production, a flaky
  // network) used to reject unhandled and leave a permanently blank box. Keep
  // the same height either way so nothing shifts when the map does load.
  if (failed) {
    return (
      <div
        className="empty"
        style={{ height: 560, width: "100%", borderRadius: 10, display: "grid", placeContent: "center", gap: 10 }}
      >
        <p style={{ margin: 0 }}>The map failed to load.</p>
        <button className="btn" type="button" onClick={() => window.location.reload()}>Reload the page</button>
      </div>
    );
  }
  return <div ref={el} style={{ height: 560, width: "100%", borderRadius: 10, overflow: "hidden" }} />;
}
