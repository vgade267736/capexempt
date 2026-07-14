export const CATEGORY_LABEL: Record<string, string> = {
  higher_ed: "Higher education",
  affiliated_nonprofit: "University-affiliated nonprofit",
  nonprofit_research: "Nonprofit research",
  gov_research: "Government research",
  unknown: "Unclassified",
};

// Fixed categorical slot per exemption category — color follows the entity, not rank.
export const CATEGORY_COLOR: Record<string, string> = {
  higher_ed: "var(--s1)",
  affiliated_nonprofit: "var(--s2)",
  nonprofit_research: "var(--s5)",
  gov_research: "var(--s3)",
  unknown: "var(--muted)",
};

export async function getJSON<T>(path: string): Promise<T> {
  const r = await fetch(path, { cache: "no-store" });
  if (!r.ok) throw new Error(`${path} -> ${r.status}`);
  return r.json();
}

export function fmt(n: number | null | undefined): string {
  if (n == null) return "—";
  return n.toLocaleString();
}
