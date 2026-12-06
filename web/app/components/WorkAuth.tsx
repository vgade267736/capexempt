// Work-authorization indicators: what we know about the employer (H-1B filing
// history, cap-exempt status, clearance-gated labs) and what the posting itself
// says (sponsorship offered or ruled out, citizens only, clearance). A
// restriction that rules this user out is marked "✕" as well as colored, so the
// meaning never rests on color alone.

export const SIGNAL_LABEL: Record<string, string> = {
  sponsors: "Sponsorship offered",
  no_sponsorship: "No sponsorship",
  citizens_only: "US citizens only",
  us_persons: "Citizens or green card",
  clearance: "Clearance required",
};

const SIGNAL_TITLE: Record<string, string> = {
  sponsors: "The posting says the employer can sponsor a work visa for this role",
  no_sponsorship: "The posting says it will not sponsor a work visa",
  citizens_only: "The posting requires US citizenship",
  us_persons: "The posting requires US citizenship or permanent residency (export control or similar)",
  clearance: "The posting requires a security clearance (usually US citizens only)",
};

type Props = {
  signals?: string[];
  excludesYou?: string[];
  lca?: number | null;
  capExempt?: boolean;
  clearanceLab?: boolean;
  compact?: boolean;
};

export function WorkAuth({ signals = [], excludesYou = [], lca, capExempt, clearanceLab, compact }: Props) {
  const items: { key: string; label: string; cls: string; title: string }[] = [];
  if (capExempt) {
    items.push({ key: "cap", label: "Cap-exempt", cls: "ok", title: "Likely exempt from the H-1B lottery (university, research nonprofit or government lab); an inference, not a USCIS ruling" });
  } else if (lca) {
    items.push({ key: "lca", label: "Sponsors H-1B", cls: "cat", title: `${lca.toLocaleString()} certified H-1B filings on record (DOL data)` });
  }
  for (const s of signals) {
    if (!SIGNAL_LABEL[s]) continue;
    const out = excludesYou.includes(s);
    items.push({
      key: s,
      label: (out ? "✕ " : "") + SIGNAL_LABEL[s],
      cls: s === "sponsors" ? "ok" : out ? "bad" : "warn",
      title: SIGNAL_TITLE[s] + (out ? ". This rules you out, based on your work-authorization answers." : ""),
    });
  }
  if (clearanceLab && !signals.includes("clearance")) {
    items.push({ key: "lab", label: "Clearance often required", cls: "warn", title: "Most technical roles at this employer need a security clearance (usually US citizens only)" });
  }
  if (!items.length) return null;
  return (
    <span className={compact ? "work-auth compact" : "work-auth"} aria-label="Work authorization">
      {items.map((i) => (
        <span key={i.key} className={`tag ${i.cls}`} title={i.title}>{i.label}</span>
      ))}
    </span>
  );
}
