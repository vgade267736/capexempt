"use client";
import { useEffect, useState } from "react";
import { getJSON, putJSON, postJSON } from "../../lib";

// ---- API shapes (see API contract) ----
type Contact = {
  name: string; email: string; phone: string; location: string;
  linkedin: string; github: string; website: string;
  first_name: string; middle_name: string; last_name: string; address: string;
};
type ApiProject = { id?: string; name: string; url?: string; start?: string; end?: string; facts: ApiFact[] };
type ApiCert = { name: string; issuer?: string; date?: string };
type ApiCustom = { title: string; items: string[] };
type ApiFact = { id?: string; text: string; metric?: string | null; tags?: string[] };
type ApiRole = {
  id?: string; title: string; org: string; location?: string | null;
  start?: string | null; end?: string | null; facts: ApiFact[];
};
type ApiEdu = {
  school: string; degree?: string | null; location?: string | null;
  start?: string | null; end?: string | null; gpa?: string | null; notes?: string | null;
};
type Profile = {
  using_example?: boolean;
  contact: Contact;
  // Values are mixed: work_authorized_us/requires_sponsorship are booleans,
  // sponsorship_note/gender/etc. are strings. Preserve the type on round-trip.
  application_answers: Record<string, string | boolean>;
  education: ApiEdu[];
  experience: ApiRole[];
  skills: Record<string, string[]>;
  other_facts: ApiFact[];
  summary?: string;
  projects?: ApiProject[];
  certifications?: ApiCert[];
  custom_sections?: ApiCustom[];
};

// ---- editable local shapes (arrays with stable client keys, tags as comma text) ----
type EditFact = { key: string; id?: string; text: string; metric: string; tags: string };
type EditRole = {
  key: string; id?: string; title: string; org: string; location: string;
  start: string; end: string; facts: EditFact[];
};
type EditEdu = {
  key: string; school: string; degree: string; location: string;
  start: string; end: string; gpa: string; notes: string;
};
type SkillGroup = { key: string; group: string; items: string };
type EditProject = { key: string; id?: string; name: string; url: string; start: string; end: string; facts: EditFact[] };
type EditCert = { key: string; name: string; issuer: string; date: string };
type EditCustom = { key: string; title: string; items: string };
type AnswerRow = { key: string; q: string; a: string | boolean };

type EditState = {
  contact: Contact;
  answers: AnswerRow[];
  education: EditEdu[];
  experience: EditRole[];
  skills: SkillGroup[];
  otherFacts: EditFact[];
  summary: string;
  projects: EditProject[];
  certs: EditCert[];
  custom: EditCustom[];
};

function uid() {
  return typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2);
}

function toEditFact(f: ApiFact): EditFact {
  return { key: uid(), id: f.id, text: f.text || "", metric: f.metric || "", tags: (f.tags || []).join(", ") };
}
function toEditRole(r: ApiRole): EditRole {
  return {
    key: uid(), id: r.id, title: r.title || "", org: r.org || "", location: r.location || "",
    start: r.start || "", end: r.end || "", facts: (r.facts || []).map(toEditFact),
  };
}
function toEditEdu(e: ApiEdu): EditEdu {
  return {
    key: uid(), school: e.school || "", degree: e.degree || "", location: e.location || "",
    start: e.start || "", end: e.end || "", gpa: e.gpa || "", notes: e.notes || "",
  };
}
function toEditState(p: Profile): EditState {
  return {
    contact: {
      name: p.contact?.name || "", email: p.contact?.email || "", phone: p.contact?.phone || "",
      location: p.contact?.location || "", linkedin: p.contact?.linkedin || "",
      github: p.contact?.github || "", website: p.contact?.website || "", address: p.contact?.address || "",
      ...splitName(p.contact),
    },
    answers: Object.entries(p.application_answers || {}).map(([q, a]) => ({ key: uid(), q, a })),
    education: (p.education || []).map(toEditEdu),
    experience: (p.experience || []).map(toEditRole),
    skills: Object.entries(p.skills || {}).map(([group, items]) => ({ key: uid(), group, items: (items || []).join(", ") })),
    otherFacts: (p.other_facts || []).map(toEditFact),
    summary: p.summary || "",
    projects: (p.projects || []).map((x) => ({ key: uid(), id: x.id, name: x.name || "", url: x.url || "", start: x.start || "", end: x.end || "", facts: (x.facts || []).map(toEditFact) })),
    certs: (p.certifications || []).map((c) => ({ key: uid(), name: c.name || "", issuer: c.issuer || "", date: c.date || "" })),
    custom: (p.custom_sections || []).map((c) => ({ key: uid(), title: c.title || "", items: (c.items || []).join("\n") })),
  };
}
function splitName(c?: Partial<Contact>): { first_name: string; middle_name: string; last_name: string } {
  if (c?.first_name || c?.last_name) return { first_name: c.first_name || "", middle_name: c.middle_name || "", last_name: c.last_name || "" };
  const parts = (c?.name || "").trim().split(/\s+/).filter(Boolean);
  return { first_name: parts[0] || "", middle_name: parts.slice(1, -1).join(" "), last_name: parts.length > 1 ? parts[parts.length - 1] : "" };
}
function splitTags(s: string): string[] {
  return s.split(",").map((x) => x.trim()).filter(Boolean);
}
function fromEditState(e: EditState): Omit<Profile, "using_example"> {
  const answers: Record<string, string | boolean> = {};
  for (const r of e.answers) { const q = r.q.trim(); if (q) answers[q] = r.a; }
  const skills: Record<string, string[]> = {};
  for (const g of e.skills) { const name = g.group.trim(); if (name) skills[name] = splitTags(g.items); }
  const full = [e.contact.first_name, e.contact.middle_name, e.contact.last_name].map((x) => x.trim()).filter(Boolean).join(" ");
  return {
    contact: { ...e.contact, name: full || e.contact.name },
    application_answers: answers,
    education: e.education.map(({ key, ...rest }) => rest),
    experience: e.experience.map((r) => ({
      id: r.id, title: r.title, org: r.org, location: r.location, start: r.start, end: r.end,
      facts: r.facts.map((f) => ({ id: f.id, text: f.text, metric: f.metric, tags: splitTags(f.tags) })),
    })),
    skills,
    other_facts: e.otherFacts.map((f) => ({ id: f.id, text: f.text, metric: f.metric, tags: splitTags(f.tags) })),
    summary: e.summary,
    projects: e.projects.filter((x) => x.name.trim()).map((x) => ({
      id: x.id, name: x.name, url: x.url, start: x.start, end: x.end,
      facts: x.facts.filter((f) => f.text.trim()).map((f) => ({ id: f.id, text: f.text, metric: f.metric, tags: splitTags(f.tags) })),
    })),
    certifications: e.certs.filter((c) => c.name.trim()).map(({ key, ...c }) => c),
    custom_sections: e.custom.filter((c) => c.title.trim()).map((c) => ({ title: c.title, items: c.items.split("\n").map((x) => x.trim()).filter(Boolean) })),
  };
}

const EMPTY_EDIT: EditState = {
  contact: { name: "", email: "", phone: "", location: "", linkedin: "", github: "", website: "", first_name: "", middle_name: "", last_name: "", address: "" },
  answers: [], education: [], experience: [], skills: [], otherFacts: [], summary: "", projects: [], certs: [], custom: [],
};

type Draft = {
  notes: string; loading: boolean; error?: string;
  suggestions?: { text: string; metric?: string | null; tags?: string[] }[]; note?: string | null;
};


const SECTIONS: [string, string][] = [
  ["personal", "Personal info"], ["preferences", "Preferences"], ["education", "Education"], ["experience", "Experience"],
  ["projects", "Projects"], ["skills", "Skills"], ["certifications", "Certifications"], ["custom", "Custom sections"],
  ["authorization", "Work authorization"], ["other", "Other facts"],
];
const LEVELS: [string, string][] = [["intern", "Internship"], ["entry", "Entry"], ["mid", "Mid"], ["senior", "Senior"], ["staff", "Staff+"], ["manager", "Manager"]];
type Prefs = Record<string, any>;

export function DetailsTab({ pid }: { pid: string }) {
  const [section, setSection] = useState("personal");
  const [loading, setLoading] = useState(true);
  const [usingExample, setUsingExample] = useState(false);
  const [edit, setEdit] = useState<EditState>(EMPTY_EDIT);
  const [orig, setOrig] = useState<string>("");
  const [prefs, setPrefs] = useState<Prefs>({});
  const [prefsOrig, setPrefsOrig] = useState<string>("");
  const [targets, setTargets] = useState("");
  const [targetsOrig, setTargetsOrig] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const q = pid ? `?profile=${encodeURIComponent(pid)}` : "";

  function load() {
    setLoading(true);
    Promise.all([
      getJSON<Profile & { meta?: { targets: string[]; targets_explicit: boolean } }>(`/api/profile${q}`),
      getJSON<{ preferences: Prefs }>("/api/candidate"),
    ]).then(([p, c]) => {
      const st = toEditState(p);
      setUsingExample(!!p.using_example); setEdit(st); setOrig(JSON.stringify(st, stripKeys));
      setPrefs(c.preferences || {}); setPrefsOrig(JSON.stringify(c.preferences || {}));
      const t = p.meta?.targets_explicit ? (p.meta.targets || []).join(", ") : "";
      setTargets(t); setTargetsOrig(t);
      setLoading(false);
    }).catch(() => setLoading(false));
  }
  useEffect(() => { if (pid) load(); }, [pid]); // eslint-disable-line react-hooks/exhaustive-deps

  const dirty = !loading && (JSON.stringify(edit, stripKeys) !== orig || JSON.stringify(prefs) !== prefsOrig || targets !== targetsOrig);

  async function save() {
    setSaving(true); setSaveErr(null); setSaveMsg(null);
    try {
      await putJSON(`/api/profile${q}`, fromEditState(edit));
      if (JSON.stringify(prefs) !== prefsOrig) await putJSON("/api/candidate", { preferences: prefs });
      if (targets !== targetsOrig) await putJSON(`/api/profiles/${pid}`, { targets: targets.split(",").map((t) => t.trim()).filter(Boolean) });
      setOrig(JSON.stringify(edit, stripKeys)); setPrefsOrig(JSON.stringify(prefs)); setTargetsOrig(targets);
      setUsingExample(false); setSaveMsg("Saved. The job feed re-scores in the background.");
      setTimeout(() => setSaveMsg(null), 3500);
    } catch (e) { setSaveErr((e as Error).message || "Couldn't save."); }
    setSaving(false);
  }

  const setContact = (field: keyof Contact, value: string) => setEdit((s) => ({ ...s, contact: { ...s.contact, [field]: value } }));
  const upd = <K extends keyof EditState>(k: K, f: (v: EditState[K]) => EditState[K]) => setEdit((s) => ({ ...s, [k]: f(s[k]) }));

  // ---- draft-from-notes (experience) ----
  function runDraft(roleKey: string, roleTitle: string) {
    const notes = drafts[roleKey]?.notes || "";
    if (!notes.trim()) return;
    setDrafts((d) => ({ ...d, [roleKey]: { ...(d[roleKey] || { notes: "" }), notes, loading: true, error: undefined } }));
    postJSON<{ facts: { text: string; metric?: string | null; tags?: string[] }[]; note: string | null }>("/api/facts/draft", { notes, role: roleTitle })
      .then((r) => setDrafts((d) => ({ ...d, [roleKey]: { ...(d[roleKey] || { notes: "" }), notes, loading: false, suggestions: r.facts, note: r.note } })))
      .catch((e: unknown) => setDrafts((d) => ({ ...d, [roleKey]: { ...(d[roleKey] || { notes: "" }), notes, loading: false, error: (e as Error).message || "Couldn't draft facts." } })));
  }

  const c = edit.contact;
  const missing = [
    !c.website && "Website", !c.github && "GitHub", !c.linkedin && "LinkedIn", !c.phone && "Phone",
    !c.location && "Location", !edit.summary.trim() && "Summary",
  ].filter(Boolean) as string[];

  if (loading) return <div className="loading">Loading…</div>;

  return (
    <div className="details">
      <nav className="details-nav" aria-label="Profile sections">
        {SECTIONS.map(([k, label]) => (
          <button key={k} type="button" className={section === k ? "on" : ""} aria-current={section === k ? "true" : undefined} onClick={() => setSection(k)}>{label}</button>
        ))}
      </nav>

      <div className="details-body">
        {usingExample && <div className="banner">You&rsquo;re viewing the example profile. Edit it and save, or use <b>Replace</b> on the Resume tab to import your own resume.</div>}

        {section === "personal" && (
          <section>
            <h2 className="details-h">Personal info</h2>
            <p className="cap">Your name, contact details and professional summary.</p>
            {missing.length > 0 && <p className="sub2">Still missing: {missing.join(", ")}</p>}
            <label className="field" style={{ marginTop: 8 }}>
              <span>Summary</span>
              <textarea rows={4} value={edit.summary} onChange={(e) => setEdit((s) => ({ ...s, summary: e.target.value }))} />
            </label>
            <p className="sub2" style={{ margin: "4px 0 14px" }}>1–2 lines that introduce you. Used on your resume when a job isn&rsquo;t tailored; tailoring writes its own from your facts.</p>
            <div className="field-grid">
              <Field label="First name *" value={c.first_name} onChange={(v) => setContact("first_name", v)} />
              <Field label="Middle name" value={c.middle_name} onChange={(v) => setContact("middle_name", v)} />
              <Field label="Last name *" value={c.last_name} onChange={(v) => setContact("last_name", v)} />
              <Field label="Email *" value={c.email} onChange={(v) => setContact("email", v)} />
              <Field label="Phone (+1 for US/Canada)" value={c.phone} onChange={(v) => setContact("phone", v)} />
              <Field label="City, state" value={c.location} onChange={(v) => setContact("location", v)} />
              <Field label="Street address (some forms ask)" value={c.address} onChange={(v) => setContact("address", v)} />
              <Field label="LinkedIn" value={c.linkedin} onChange={(v) => setContact("linkedin", v)} />
              <Field label="GitHub" value={c.github} onChange={(v) => setContact("github", v)} />
              <Field label="Website" value={c.website} onChange={(v) => setContact("website", v)} />
            </div>
          </section>
        )}

        {section === "preferences" && (
          <section>
            <h2 className="details-h">Preferences</h2>
            <p className="cap">What the job feed and autopilot look for. Shared by all your profiles; target roles belong to this one.</p>
            <label className="field">
              <span>Target roles for this profile (comma-separated; empty = the titles on your resume)</span>
              <input type="text" value={targets} onChange={(e) => setTargets(e.target.value)} />
            </label>
            <fieldset className="onb-fs" style={{ marginTop: 12 }}>
              <legend>Work arrangement</legend>
              {[["in_person", "In person"], ["hybrid", "Hybrid"], ["remote", "Remote"]].map(([k, label]) => (
                <label className="check" key={k}><input type="checkbox" checked={prefs[k] !== false} onChange={(e) => setPrefs({ ...prefs, [k]: e.target.checked })} /> {label}</label>
              ))}
              <label className="check"><input type="checkbox" checked={!!prefs.relocate} onChange={(e) => setPrefs({ ...prefs, relocate: e.target.checked })} /> Willing to relocate</label>
            </fieldset>
            <fieldset className="onb-fs">
              <legend>Levels</legend>
              {LEVELS.map(([k, label]) => {
                const on = (prefs.levels || []).includes(k);
                return <label className="check" key={k}><input type="checkbox" checked={on} onChange={() => setPrefs({ ...prefs, levels: on ? prefs.levels.filter((x: string) => x !== k) : [...(prefs.levels || []), k] })} /> {label}</label>;
              })}
            </fieldset>
            <div className="field-grid">
              <Field label="Preferred locations (comma-separated)" value={(prefs.locations || []).join(", ")}
                onChange={(v) => setPrefs({ ...prefs, locations: v.split(",").map((x) => x.trim()).filter(Boolean) })} />
              <Field label="Minimum salary (USD / yr)" value={String(prefs.min_salary || "")} onChange={(v) => setPrefs({ ...prefs, min_salary: v.replace(/[^0-9]/g, "") })} />
            </div>
          </section>
        )}

        {section === "education" && (
          <section>
            <h2 className="details-h">Education</h2>
            <div className="stack">
              {edit.education.map((ed) => (
                <div className="subcard" key={ed.key}>
                  <div className="field-grid">
                    {(["school", "degree", "location", "start", "end", "gpa"] as (keyof EditEdu)[]).map((k) => (
                      <Field key={k} label={k === "gpa" ? "GPA" : k[0].toUpperCase() + k.slice(1)} value={ed[k] as string}
                        onChange={(v) => upd("education", (xs) => xs.map((e) => (e.key === ed.key ? { ...e, [k]: v } : e)))} />
                    ))}
                  </div>
                  <label className="field" style={{ marginTop: 10 }}><span>Notes (coursework, honors)</span>
                    <textarea rows={2} value={ed.notes} onChange={(e) => upd("education", (xs) => xs.map((x) => (x.key === ed.key ? { ...x, notes: e.target.value } : x)))} /></label>
                  <button className="linkish" style={{ marginTop: 8 }} onClick={() => upd("education", (xs) => xs.filter((x) => x.key !== ed.key))}>Remove</button>
                </div>
              ))}
              {edit.education.length === 0 && <div className="sub2">No education entries yet.</div>}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("education", (xs) => [...xs, toEditEdu({ school: "" })])}>+ Add education</button>
          </section>
        )}

        {section === "experience" && (
          <section>
            <h2 className="details-h">Experience</h2>
            <p className="cap">Each bullet is a fact. Tailoring can reword and reorder them per job, never add to them.</p>
            <div className="stack">
              {edit.experience.map((role) => {
                const d = drafts[role.key];
                const setRole = (k: keyof EditRole, v: string) => upd("experience", (xs) => xs.map((r) => (r.key === role.key ? { ...r, [k]: v } : r)));
                const setFacts = (f: (fs: EditFact[]) => EditFact[]) => upd("experience", (xs) => xs.map((r) => (r.key === role.key ? { ...r, facts: f(r.facts) } : r)));
                return (
                  <div className="subcard" key={role.key}>
                    <div className="field-grid">
                      <Field label="Title" value={role.title} onChange={(v) => setRole("title", v)} />
                      <Field label="Organization" value={role.org} onChange={(v) => setRole("org", v)} />
                      <Field label="Location" value={role.location} onChange={(v) => setRole("location", v)} />
                      <Field label="Start" value={role.start} onChange={(v) => setRole("start", v)} />
                      <Field label="End" value={role.end} onChange={(v) => setRole("end", v)} />
                    </div>
                    <FactList facts={role.facts} onChange={setFacts} />
                    <details style={{ marginTop: 10 }}>
                      <summary className="sub2">Draft bullets from rough notes</summary>
                      <textarea rows={2} aria-label="Rough notes about this role" placeholder="e.g. built the billing pipeline, cut invoice errors, led 2 interns…"
                        value={d?.notes || ""} onChange={(e) => setDrafts((x) => ({ ...x, [role.key]: { ...(x[role.key] || { loading: false }), notes: e.target.value } }))} style={{ marginTop: 6 }} />
                      <button className="btn small" style={{ marginTop: 6 }} disabled={d?.loading || !(d?.notes || "").trim()} onClick={() => runDraft(role.key, role.title)}>
                        {d?.loading ? <><span className="spinner" />Drafting…</> : "Draft"}
                      </button>
                      {d?.error && <p className="qa-note" style={{ color: "var(--serious)" }}>{d.error}</p>}
                      {(d?.suggestions || []).map((sg, i) => (
                        <div key={i} className="subcard" style={{ marginTop: 6, display: "flex", gap: 10, justifyContent: "space-between" }}>
                          <span style={{ fontSize: 13 }}>{sg.text}</span>
                          <button className="btn small" onClick={() => {
                            setFacts((fs) => [...fs, { key: uid(), text: sg.text, metric: sg.metric || "", tags: (sg.tags || []).join(", ") }]);
                            setDrafts((x) => ({ ...x, [role.key]: { ...x[role.key], suggestions: (x[role.key].suggestions || []).filter((_, j) => j !== i) } }));
                          }}>Add</button>
                        </div>
                      ))}
                    </details>
                    <button className="linkish" style={{ marginTop: 8 }} onClick={() => upd("experience", (xs) => xs.filter((r) => r.key !== role.key))}>Remove role</button>
                  </div>
                );
              })}
              {edit.experience.length === 0 && <div className="sub2">No roles yet.</div>}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("experience", (xs) => [...xs, toEditRole({ title: "", org: "", facts: [] })])}>+ Add role</button>
          </section>
        )}

        {section === "projects" && (
          <section>
            <h2 className="details-h">Projects</h2>
            <p className="cap">Personal, academic or open-source work. Bullets are facts tailoring can use, like experience.</p>
            <div className="stack">
              {edit.projects.map((pj) => {
                const setP = (k: keyof EditProject, v: string) => upd("projects", (xs) => xs.map((x) => (x.key === pj.key ? { ...x, [k]: v } : x)));
                return (
                  <div className="subcard" key={pj.key}>
                    <div className="field-grid">
                      <Field label="Project name" value={pj.name} onChange={(v) => setP("name", v)} />
                      <Field label="Link" value={pj.url} onChange={(v) => setP("url", v)} />
                      <Field label="Start" value={pj.start} onChange={(v) => setP("start", v)} />
                      <Field label="End" value={pj.end} onChange={(v) => setP("end", v)} />
                    </div>
                    <FactList facts={pj.facts} onChange={(f) => upd("projects", (xs) => xs.map((x) => (x.key === pj.key ? { ...x, facts: f(x.facts) } : x)))} />
                    <button className="linkish" style={{ marginTop: 8 }} onClick={() => upd("projects", (xs) => xs.filter((x) => x.key !== pj.key))}>Remove project</button>
                  </div>
                );
              })}
              {edit.projects.length === 0 && <div className="sub2">No projects yet.</div>}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("projects", (xs) => [...xs, { key: uid(), name: "", url: "", start: "", end: "", facts: [] }])}>+ Add project</button>
          </section>
        )}

        {section === "skills" && (
          <section>
            <h2 className="details-h">Skills</h2>
            <p className="cap">Grouped as they appear on your resume. Matching uses every skill listed here.</p>
            <div className="stack">
              {edit.skills.map((g) => (
                <div key={g.key} className="row3">
                  <Field label="Group" value={g.group} onChange={(v) => upd("skills", (xs) => xs.map((x) => (x.key === g.key ? { ...x, group: v } : x)))} />
                  <Field label="Skills (comma-separated)" value={g.items} onChange={(v) => upd("skills", (xs) => xs.map((x) => (x.key === g.key ? { ...x, items: v } : x)))} />
                  <button className="icon-btn" aria-label="Remove skill group" onClick={() => upd("skills", (xs) => xs.filter((x) => x.key !== g.key))}>×</button>
                </div>
              ))}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("skills", (xs) => [...xs, { key: uid(), group: "", items: "" }])}>+ Add skill group</button>
          </section>
        )}

        {section === "certifications" && (
          <section>
            <h2 className="details-h">Certifications</h2>
            <div className="stack">
              {edit.certs.map((ct) => (
                <div key={ct.key} className="row4">
                  {(["name", "issuer", "date"] as (keyof EditCert)[]).map((k) => (
                    <Field key={k} label={k === "name" ? "Certification" : k[0].toUpperCase() + k.slice(1)} value={ct[k]}
                      onChange={(v) => upd("certs", (xs) => xs.map((x) => (x.key === ct.key ? { ...x, [k]: v } : x)))} />
                  ))}
                  <button className="icon-btn" aria-label="Remove certification" onClick={() => upd("certs", (xs) => xs.filter((x) => x.key !== ct.key))}>×</button>
                </div>
              ))}
              {edit.certs.length === 0 && <div className="sub2">None yet.</div>}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("certs", (xs) => [...xs, { key: uid(), name: "", issuer: "", date: "" }])}>+ Add certification</button>
          </section>
        )}

        {section === "custom" && (
          <section>
            <h2 className="details-h">Custom sections</h2>
            <p className="cap">Anything else for your resume (Publications, Awards, Volunteering). One item per line.</p>
            <div className="stack">
              {edit.custom.map((cs) => (
                <div className="subcard" key={cs.key}>
                  <Field label="Section title" value={cs.title} onChange={(v) => upd("custom", (xs) => xs.map((x) => (x.key === cs.key ? { ...x, title: v } : x)))} />
                  <label className="field" style={{ marginTop: 8 }}><span>Items (one per line)</span>
                    <textarea rows={4} value={cs.items} onChange={(e) => upd("custom", (xs) => xs.map((x) => (x.key === cs.key ? { ...x, items: e.target.value } : x)))} /></label>
                  <button className="linkish" style={{ marginTop: 8 }} onClick={() => upd("custom", (xs) => xs.filter((x) => x.key !== cs.key))}>Remove section</button>
                </div>
              ))}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("custom", (xs) => [...xs, { key: uid(), title: "", items: "" }])}>+ Add section</button>
          </section>
        )}

        {section === "authorization" && (
          <section>
            <h2 className="details-h">Work authorization and standing answers</h2>
            <p className="cap">Answers every application asks for. Shared by all profiles.</p>
            <div className="stack">
              {edit.answers.map((r) => (
                <div key={r.key} className="row3">
                  <Field label="Question" value={r.q} onChange={(v) => upd("answers", (xs) => xs.map((x) => (x.key === r.key ? { ...x, q: v } : x)))} />
                  {typeof r.a === "boolean" ? (
                    <label className="field"><span>Answer</span>
                      <label className="check" style={{ marginTop: 6 }}><input type="checkbox" checked={r.a} onChange={(e) => upd("answers", (xs) => xs.map((x) => (x.key === r.key ? { ...x, a: e.target.checked } : x)))} /> {r.a ? "Yes" : "No"}</label>
                    </label>
                  ) : (
                    <Field label="Answer" value={String(r.a)} onChange={(v) => upd("answers", (xs) => xs.map((x) => (x.key === r.key ? { ...x, a: v } : x)))} />
                  )}
                  <button className="icon-btn" aria-label="Remove answer" onClick={() => upd("answers", (xs) => xs.filter((x) => x.key !== r.key))}>×</button>
                </div>
              ))}
            </div>
            <button className="btn" style={{ marginTop: 12 }} onClick={() => upd("answers", (xs) => [...xs, { key: uid(), q: "", a: "" }])}>+ Add answer</button>
          </section>
        )}

        {section === "other" && (
          <section>
            <h2 className="details-h">Other facts</h2>
            <p className="cap">Awards or anything not tied to a role or project. Tailoring can use these too.</p>
            <FactList facts={edit.otherFacts} onChange={(f) => upd("otherFacts", f)} />
          </section>
        )}

        <div className="details-save">
          <button className="btn" onClick={load} disabled={!dirty || saving}>Cancel</button>
          <button className="btn primary" onClick={save} disabled={!dirty || saving}>{saving ? <><span className="spinner" />Saving…</> : "Save changes"}</button>
          {saveMsg && <span className="tag ok" role="status">{saveMsg}</span>}
          {saveErr && <span className="tag warn" role="alert">{saveErr}</span>}
          {dirty && !saving && <span className="sub2">Unsaved changes</span>}
        </div>
      </div>
    </div>
  );
}

// Client-only keys change on every load; ignore them when checking for edits.
function stripKeys(k: string, v: unknown) { return k === "key" ? undefined : v; }

function FactList({ facts, onChange }: { facts: EditFact[]; onChange: (f: (fs: EditFact[]) => EditFact[]) => void }) {
  return (
    <div style={{ marginTop: 10 }}>
      <div className="sub2" style={{ marginBottom: 6 }}>Bullets</div>
      <div className="stack" style={{ gap: 6 }}>
        {facts.map((f) => (
          <div key={f.key} className="fact-row">
            <textarea aria-label="Bullet" rows={2} value={f.text} onChange={(e) => onChange((fs) => fs.map((x) => (x.key === f.key ? { ...x, text: e.target.value } : x)))} />
            <input type="text" aria-label="Tags" placeholder="tags, comma-separated" value={f.tags} onChange={(e) => onChange((fs) => fs.map((x) => (x.key === f.key ? { ...x, tags: e.target.value } : x)))} />
            <button className="icon-btn" aria-label="Remove bullet" onClick={() => onChange((fs) => fs.filter((x) => x.key !== f.key))}>×</button>
          </div>
        ))}
        {facts.length === 0 && <div className="sub2">No bullets yet.</div>}
      </div>
      <button className="btn small" style={{ marginTop: 8 }} onClick={() => onChange((fs) => [...fs, toEditFact({ text: "" })])}>+ Add bullet</button>
    </div>
  );
}

function Field({ label, value, onChange }: { label: string; value: string; onChange: (v: string) => void }) {
  return (
    <label className="field">
      <span>{label}</span>
      <input type="text" value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
