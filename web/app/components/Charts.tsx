"use client";

// Lightweight, palette-compliant charts built as plain HTML/SVG per the dataviz
// method: thin marks, 4px rounded data-ends, recessive axes, direct labels,
// per-mark hover. Values wear ink tokens; only the mark carries color.

export type BarDatum = { name: string; value: number; color?: string; hint?: string };

export function BarChart({ data, unit = "" }: { data: BarDatum[]; unit?: string }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  return (
    <div className="bars">
      {data.map((d) => (
        <div className="bar-row" key={d.name} title={d.hint || `${d.name}: ${d.value}${unit}`}>
          <span className="name">{d.name}</span>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{ width: `${(d.value / max) * 100}%`, background: d.color || "var(--s1)" }}
            />
          </div>
          <span className="val">{d.value.toLocaleString()}{unit}</span>
        </div>
      ))}
    </div>
  );
}

export function Histogram({
  data,
}: {
  data: { bucket: string; lo: number; hi: number; count: number }[];
}) {
  const max = Math.max(1, ...data.map((d) => d.count));
  return (
    <div className="hist">
      {data.map((d) => (
        <div className="col" key={d.bucket} title={`relevance ${d.lo.toFixed(2)}–${d.hi.toFixed(2)}: ${d.count} jobs`}>
          <span className="colval">{d.count}</span>
          <div className="colbar" style={{ height: `${(d.count / max) * 100}%` }} />
          <span className="colcap">{d.lo.toFixed(2)}</span>
        </div>
      ))}
    </div>
  );
}
