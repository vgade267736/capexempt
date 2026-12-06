export const CATEGORY_LABEL: Record<string, string> = {
  higher_ed: "Higher education",
  affiliated_nonprofit: "University-affiliated nonprofit",
  nonprofit_research: "Nonprofit research",
  gov_research: "Government research",
  cap_subject: "Cap-subject (lottery)",
  unknown: "No H-1B classification",
};

// Fixed categorical slot per exemption category — color follows the entity, not rank.
export const CATEGORY_COLOR: Record<string, string> = {
  higher_ed: "var(--s1)",
  affiliated_nonprofit: "var(--s2)",
  nonprofit_research: "var(--s5)",
  gov_research: "var(--s3)",
  cap_subject: "var(--s8)",
  unknown: "var(--muted)",
};

// Turn a failed response into an Error carrying the backend's own message.
// Endpoints return `{"error": "..."}` on 4xx/5xx (e.g. "No API key set for
// Claude (Anthropic)…") — surfacing that is far more useful than a bare status.
async function apiError(path: string, r: Response): Promise<Error> {
  let detail = "";
  try {
    const body = await r.json();
    detail = typeof body?.error === "string" ? body.error : "";
  } catch {
    /* non-JSON body */
  }
  return new Error(detail || `${path} -> ${r.status}`);
}

export async function getJSON<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw await apiError(path, r);
  return r.json();
}

export async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw await apiError(path, r);
  return r.json();
}

export async function putJSON<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw await apiError(path, r);
  return r.json();
}

// Multipart upload (e.g. resume import) — pass a pre-built FormData.
export async function upload<T>(path: string, form: FormData): Promise<T> {
  const r = await fetch(path, { method: "POST", body: form });
  if (!r.ok) throw await apiError(path, r);
  return r.json();
}

export function fmt(n: number | null | undefined): string {
  if (n == null) return "—";
  return n.toLocaleString();
}

// GeoJSON carries full state names; employers carry 2-letter codes.
export const STATE_ABBR: Record<string, string> = {
  Alabama: "AL", Alaska: "AK", Arizona: "AZ", Arkansas: "AR", California: "CA",
  Colorado: "CO", Connecticut: "CT", Delaware: "DE", "District of Columbia": "DC",
  Florida: "FL", Georgia: "GA", Hawaii: "HI", Idaho: "ID", Illinois: "IL",
  Indiana: "IN", Iowa: "IA", Kansas: "KS", Kentucky: "KY", Louisiana: "LA",
  Maine: "ME", Maryland: "MD", Massachusetts: "MA", Michigan: "MI", Minnesota: "MN",
  Mississippi: "MS", Missouri: "MO", Montana: "MT", Nebraska: "NE", Nevada: "NV",
  "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY",
  "North Carolina": "NC", "North Dakota": "ND", Ohio: "OH", Oklahoma: "OK",
  Oregon: "OR", Pennsylvania: "PA", "Rhode Island": "RI", "South Carolina": "SC",
  "South Dakota": "SD", Tennessee: "TN", Texas: "TX", Utah: "UT", Vermont: "VT",
  Virginia: "VA", Washington: "WA", "West Virginia": "WV", Wisconsin: "WI",
  Wyoming: "WY", "Puerto Rico": "PR",
};

// Approximate geographic center of each state, for placing map markers.
export const STATE_CENTROID: Record<string, [number, number]> = {
  AL: [32.8, -86.8], AK: [64.0, -152.0], AZ: [34.3, -111.7], AR: [34.9, -92.4],
  CA: [37.2, -119.3], CO: [39.0, -105.5], CT: [41.6, -72.7], DE: [39.0, -75.5],
  DC: [38.9, -77.0], FL: [28.6, -82.4], GA: [32.6, -83.4], HI: [20.3, -156.4],
  ID: [44.4, -114.6], IL: [40.0, -89.2], IN: [39.9, -86.3], IA: [42.0, -93.5],
  KS: [38.5, -98.4], KY: [37.5, -85.3], LA: [31.0, -92.0], ME: [45.4, -69.2],
  MD: [39.0, -76.8], MA: [42.3, -71.8], MI: [44.3, -85.4], MN: [46.3, -94.3],
  MS: [32.7, -89.7], MO: [38.4, -92.5], MT: [47.0, -109.6], NE: [41.5, -99.8],
  NV: [39.3, -116.6], NH: [43.7, -71.6], NJ: [40.2, -74.7], NM: [34.4, -106.1],
  NY: [42.9, -75.5], NC: [35.5, -79.4], ND: [47.5, -100.5], OH: [40.3, -82.8],
  OK: [35.6, -97.5], OR: [44.0, -120.5], PA: [40.9, -77.8], RI: [41.7, -71.5],
  SC: [33.9, -80.9], SD: [44.4, -100.2], TN: [35.9, -86.4], TX: [31.5, -99.3],
  UT: [39.3, -111.7], VT: [44.1, -72.7], VA: [37.5, -78.9], WA: [47.4, -120.5],
  WV: [38.6, -80.6], WI: [44.6, -89.9], WY: [43.0, -107.5], PR: [18.2, -66.4],
};

// Deterministic small lat/lng offset (degrees) so co-state employers spread out.
// Deterministic per-employer offset. `radius` is the max spread in degrees:
// ~0.9 fans employers across a whole state (the no-city fallback), while a
// small radius just de-overlaps employers that geocoded to the same city point
// (every "New York, NY" employer lands on one coordinate otherwise).
export function jitter(seed: string, radius = 0.9): [number, number] {
  let h = 0;
  for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) | 0;
  const a = ((h >>> 0) % 1000) / 1000;
  const b = (((h >>> 10) >>> 0) % 1000) / 1000;
  const r = radius * Math.sqrt(a);
  const t = 2 * Math.PI * b;
  return [Math.sin(t) * r, Math.cos(t) * r * 1.3];  // [dLat, dLng]
}

export async function patchJSON<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!r.ok) throw await apiError(path, r);
  return r.json();
}

// Application lifecycle, shared by the queue and the review page.
export const RUNNING_STATUSES = ["tailoring", "filling", "submitting"];
// Pipeline order for the tracker.
export const PIPELINE = ["applied", "assessment", "interview", "offer"];
export const APP_STATUS_TAG: Record<string, string> = {
  tailored: "", filled: "cat", submitted: "ok", interview: "ok", offer: "ok",
  needs_user: "warn", rejected: "warn", error: "warn", withdrawn: "",
  resume_review: "warn", assessment: "ok", closed: "", stopped: "warn",
};
export const APP_STATUS_LABEL: Record<string, string> = {
  tailoring: "Tailoring…", tailored: "Resume ready", filling: "Filling form…",
  filled: "Awaiting review", needs_user: "Needs you", submitting: "Submitting…",
  submitted: "Submitted", interview: "Interview", offer: "Offer", rejected: "Rejected",
  withdrawn: "Withdrawn", error: "Error", queued: "Queued",
  resume_review: "Approve resume", assessment: "Assessment", closed: "Closed",
  stopped: "Stopped",
};

// Company filter options: everyone, H-1B sponsors, any cap-exempt employer,
// then each H-1B category.
export const CATEGORY_FILTERS: [string, string][] = [
  ["", "All companies"],
  ["sponsors", "Sponsors H-1B"],
  ["cap_exempt", "Cap-exempt only (no lottery)"],
  ...Object.entries(CATEGORY_LABEL),
];
