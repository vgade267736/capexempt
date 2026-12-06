"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getJSON, postJSON, putJSON, upload } from "../lib";

type Dict = Record<string, any>;
type Candidate = {
  contact: Dict; application_answers: Dict; preferences: Dict; apply_style: Dict;
  onboarded: boolean; has_profile: boolean;
};
type Settings = {
  submit_mode: "review" | "auto";
  inbox: { address: string; imap_host: string; has_password: boolean };
  has_ats_password: boolean;
};
type ProfileMeta = { meta: { id: string; name: string; targets: string[] }; experience: unknown[]; skills: Dict };

const STEPS = ["Resume", "Contact", "Work authorization", "Preferences", "How to apply", "Voluntary questions"];
const BASES = [
  ["us_citizen", "U.S. citizen"], ["permanent_resident", "Permanent resident (green card)"],
  ["opt", "F-1 OPT"], ["stem_opt", "F-1 STEM OPT"], ["cpt", "F-1 CPT"], ["h1b", "H-1B"],
  ["h4_ead", "H-4 EAD"], ["other", "Other work authorization"],
];
const LEVELS = [["intern", "Internship"], ["entry", "Entry level"], ["mid", "Mid level"], ["senior", "Senior"], ["staff", "Staff / principal"], ["manager", "Manager"]];
const DECLINE = "Decline to self-identify";

export default function Onboarding() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [c, setC] = useState<Candidate | null>(null);
  const [s, setS] = useState<Settings | null>(null);
  const [prof, setProf] = useState<ProfileMeta | null>(null);
  const [targets, setTargets] = useState("");
  const [atsPw, setAtsPw] = useState(["", ""]);
  const [inboxPw, setInboxPw] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    Promise.all([getJSON<Candidate>("/api/candidate"), getJSON<Settings>("/api/settings"), getJSON<ProfileMeta>("/api/profile")])
      .then(([cand, set, p]) => {
        setC({
          ...cand,
          apply_style: { resume_edits: "honest", auto_approve_edits: true, cover_letter: true, ...cand.apply_style },
          preferences: { in_person: true, hybrid: true, remote: true, ...cand.preferences },
        });
        setS(set); setProf(p); setTargets((p.meta?.targets || []).join(", "));
      })
      .catch((e) => setErr(String(e.message || e)));
  }, []);

  if (!c || !s) return <div className="loading">{err || "Loading…"}</div>;

  const set = (section: keyof Candidate, key: string, value: unknown) =>
    setC((cur) => (cur ? { ...cur, [section]: { ...(cur[section] as Dict), [key]: value } } : cur));
  const a = c.application_answers, ct = c.contact, pr = c.preferences, st = c.apply_style;
  const optLike = a.authorization_basis === "opt" || a.authorization_basis === "stem_opt";

  async function importResume() {
    if (!file) return;
    setBusy(true); setErr("");
    try {
      const f = new FormData(); f.append("file", file);
      const parsed = await upload<Dict>("/api/profile/import", f);
      await putJSON("/api/profile", parsed);
      const [cand, p] = await Promise.all([getJSON<Candidate>("/api/candidate"), getJSON<ProfileMeta>("/api/profile")]);
      setC((cur) => (cur ? { ...cur, contact: cand.contact, has_profile: true } : cur));
      setProf(p); setTargets((p.meta?.targets || []).join(", "));
    } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }

  async function saveStep(): Promise<boolean> {
    setErr("");
    try {
      if (step === 1) await putJSON("/api/candidate", { contact: ct });
      if (step === 2) await putJSON("/api/candidate", { application_answers: a });
      if (step === 3) {
        await putJSON("/api/candidate", { preferences: pr, application_answers: { willing_to_relocate: !!pr.relocate } });
        const list = targets.split(",").map((t) => t.trim()).filter(Boolean);
        if (prof) await putJSON(`/api/profiles/${prof.meta.id}`, { targets: list });
      }
      if (step === 4) {
        if (atsPw[0] && atsPw[0] !== atsPw[1]) { setErr("The two ATS passwords don't match."); return false; }
        await putJSON("/api/candidate", { apply_style: st });
        await putJSON("/api/settings", {
          submit_mode: s!.submit_mode,
          ...(atsPw[0] ? { ats_password: atsPw[0] } : {}),
          inbox: { address: s!.inbox.address, imap_host: s!.inbox.imap_host, ...(inboxPw ? { password: inboxPw } : {}) },
        });
      }
      if (step === 5) {
        await putJSON("/api/candidate", { application_answers: a, onboarded: true });
      }
      return true;
    } catch (e) { setErr((e as Error).message); return false; }
  }

  async function next() {
    setBusy(true);
    const ok = await saveStep();
    setBusy(false);
    if (!ok) return;
    if (step === STEPS.length - 1) router.push("/jobs");
    else setStep(step + 1);
  }

  return (
    <div className="onb">
      <div className="head" style={{ marginBottom: 10 }}>
        <div>
          <h1>Set up your job search</h1>
          <p>Everything here drives which jobs you see and how the agent fills applications. You can change any of it later.</p>
        </div>
      </div>

      <ol className="onb-steps" aria-label="Setup steps">
        {STEPS.map((label, i) => (
          <li key={label} className={i === step ? "on" : i < step ? "done" : ""} aria-current={i === step ? "step" : undefined}>
            <button type="button" onClick={() => setStep(i)}>{i < step ? "✓ " : `${i + 1}. `}{label}</button>
          </li>
        ))}
      </ol>

      {err && <div className="banner" role="alert">{err}</div>}

      <div className="card onb-card">
        {step === 0 && (
          <>
            <h2 className="onb-h">Start with your resume</h2>
            <p className="cap">Matching, tailoring and every answer the agent writes come from it, so this matters most.</p>
            {c.has_profile && prof && (
              <div className="banner info">
                Your resume is in: {prof.experience.length} roles, {Object.values(prof.skills || {}).flat().length} skills.
                You can review every fact on the Resume page, or upload a newer version below.
              </div>
            )}
            <label className="field">
              <span>Resume (PDF or DOCX)</span>
              <input type="file" accept=".pdf,.docx" onChange={(e) => setFile(e.target.files?.[0] || null)} />
            </label>
            <button className="btn" style={{ marginTop: 10 }} disabled={!file || busy} onClick={importResume}>
              {busy ? "Reading…" : c.has_profile ? "Replace with this resume" : "Import resume"}
            </button>
          </>
        )}

        {step === 1 && (
          <>
            <h2 className="onb-h">Contact details</h2>
            <p className="cap">
              Used on your resume and cover letters. {s.inbox.address
                ? <>Applications themselves go out under your dedicated inbox, <b>{s.inbox.address}</b>.</>
                : "Set up a dedicated inbox in the How to apply step so ATS email doesn't flood your personal mail."}
            </p>
            <div className="field-grid">
              {[["name", "Full name"], ["email", "Personal email"], ["phone", "Phone"], ["location", "City, state"],
                ["address", "Street address (some forms ask)"], ["linkedin", "LinkedIn URL"], ["github", "GitHub URL"], ["website", "Website"]]
                .map(([k, label]) => (
                  <label className="field" key={k}>
                    <span>{label}</span>
                    <input type="text" value={ct[k] || ""} onChange={(e) => set("contact", k, e.target.value)} />
                  </label>
                ))}
            </div>
          </>
        )}

        {step === 2 && (
          <>
            <h2 className="onb-h">Work authorization</h2>
            <p className="cap">Every application asks this, and getting it wrong ends an application early. The agent answers these exactly as set here.</p>
            <div className="field-grid">
              <label className="field">
                <span>Country of citizenship</span>
                <input type="text" value={a.citizenship_country || ""} onChange={(e) => set("application_answers", "citizenship_country", e.target.value)} />
              </label>
              <YesNo label="Legally authorized to work in the U.S.?" value={a.work_authorized_us} onChange={(v) => set("application_answers", "work_authorized_us", v)} />
              <YesNo label="Will you now or in the future require sponsorship?" value={a.requires_sponsorship} onChange={(v) => set("application_answers", "requires_sponsorship", v)} />
              <label className="field">
                <span>Authorization basis</span>
                <select aria-label="Authorization basis" value={a.authorization_basis || ""} onChange={(e) => set("application_answers", "authorization_basis", e.target.value)}>
                  <option value="">Choose…</option>
                  {BASES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
              </label>
              {optLike && (
                <>
                  <label className="field">
                    <span>OPT status</span>
                    <select aria-label="OPT status" value={a.opt_status || ""} onChange={(e) => set("application_answers", "opt_status", e.target.value)}>
                      <option value="">Choose…</option>
                      <option value="pre_completion">Pre-completion</option>
                      <option value="post_completion">Post-completion</option>
                    </select>
                  </label>
                  <label className="field">
                    <span>EAD valid until</span>
                    <input type="text" placeholder="YYYY-MM-DD" value={a.ead_expiry || ""} onChange={(e) => set("application_answers", "ead_expiry", e.target.value)} />
                  </label>
                </>
              )}
              <label className="field">
                <span>Earliest start</span>
                <input type="text" placeholder="e.g. 2 weeks" value={a.earliest_start_date || ""} onChange={(e) => set("application_answers", "earliest_start_date", e.target.value)} />
              </label>
            </div>
            <label className="field" style={{ marginTop: 12 }}>
              <span>Sponsorship note (used for free-text visa questions)</span>
              <input type="text" value={a.sponsorship_note || ""} onChange={(e) => set("application_answers", "sponsorship_note", e.target.value)} />
            </label>
          </>
        )}

        {step === 3 && (
          <>
            <h2 className="onb-h">What you're looking for</h2>
            <p className="cap">These narrow the job feed. Target roles start from the titles on your resume; edit them to aim the matching.</p>
            <fieldset className="onb-fs">
              <legend>Work arrangement</legend>
              {[["in_person", "In person"], ["hybrid", "Hybrid"], ["remote", "Remote"]].map(([k, label]) => (
                <label className="check" key={k}>
                  <input type="checkbox" checked={pr[k] !== false} onChange={(e) => set("preferences", k, e.target.checked)} /> {label}
                </label>
              ))}
              <label className="check">
                <input type="checkbox" checked={!!pr.relocate} onChange={(e) => set("preferences", "relocate", e.target.checked)} /> Willing to relocate
              </label>
            </fieldset>
            <fieldset className="onb-fs">
              <legend>Levels</legend>
              {LEVELS.map(([k, label]) => {
                const on = (pr.levels || []).includes(k);
                return (
                  <label className="check" key={k}>
                    <input type="checkbox" checked={on} onChange={() => set("preferences", "levels", on ? (pr.levels || []).filter((x: string) => x !== k) : [...(pr.levels || []), k])} /> {label}
                  </label>
                );
              })}
            </fieldset>
            <div className="field-grid">
              <label className="field">
                <span>Target roles (comma-separated)</span>
                <input type="text" value={targets} onChange={(e) => setTargets(e.target.value)} />
              </label>
              <label className="field">
                <span>Preferred locations (optional)</span>
                <input type="text" placeholder="e.g. New York, Boston, Remote" value={(pr.locations || []).join(", ")}
                  onChange={(e) => set("preferences", "locations", e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />
              </label>
              <label className="field">
                <span>Minimum salary (USD / yr, optional)</span>
                <input type="text" inputMode="numeric" value={pr.min_salary || ""} onChange={(e) => set("preferences", "min_salary", e.target.value.replace(/[^0-9]/g, ""))} />
              </label>
            </div>
          </>
        )}

        {step === 4 && (
          <>
            <h2 className="onb-h">How the agent applies</h2>
            <fieldset className="onb-fs col">
              <legend>Resume changes per job</legend>
              {[["none", "No changes", "Send your resume exactly as it is."],
                ["honest", "Honest (recommended)", "Pick and reword your real experience to mirror each posting. Nothing is added that your resume doesn't support."],
                ["aggressive", "Aggressive", "Also draft bullets for requirements your resume doesn't cover. They're marked unverified, and you should check every one."]]
                .map(([k, label, desc]) => (
                  <label className="check top" key={k}>
                    <input type="radio" name="edits" checked={st.resume_edits === k} onChange={() => set("apply_style", "resume_edits", k)} />
                    <span><b>{label}.</b> {desc}</span>
                  </label>
                ))}
            </fieldset>
            <fieldset className="onb-fs col">
              <legend>Approvals</legend>
              <label className="check top">
                <input type="checkbox" checked={st.auto_approve_edits !== false} onChange={(e) => set("apply_style", "auto_approve_edits", e.target.checked)} />
                <span><b>Auto-approve resume edits.</b> Off: the agent pauses after tailoring so you can compare and edit each change first.</span>
              </label>
              <label className="check top">
                <input type="checkbox" checked={!!st.cover_letter} onChange={(e) => set("apply_style", "cover_letter", e.target.checked)} />
                <span><b>Write a cover letter</b> for each job, from your real experience, and attach it where the form allows.</span>
              </label>
              <label className="check top">
                <input type="checkbox" checked={s.submit_mode === "review"} onChange={(e) => setS({ ...s, submit_mode: e.target.checked ? "review" : "auto" })} />
                <span><b>Review before submit.</b> Off: applications are submitted automatically once filled, unless something is missing or uncertain.</span>
              </label>
            </fieldset>
            <fieldset className="onb-fs col">
              <legend>Dedicated application inbox</legend>
              <p className="cap" style={{ margin: 0 }}>
                A separate email address just for applications (e.g. a new Gmail). The agent applies with it, reads it for confirmations,
                interview invites and verification codes, and updates your tracker. For Gmail, turn on 2-step verification and create an
                <a className="link" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noreferrer"> app password ↗</a>.
              </p>
              <div className="field-grid">
                <label className="field"><span>Inbox address</span>
                  <input type="text" value={s.inbox.address} onChange={(e) => setS({ ...s, inbox: { ...s.inbox, address: e.target.value } })} /></label>
                <label className="field"><span>IMAP server</span>
                  <input type="text" value={s.inbox.imap_host} onChange={(e) => setS({ ...s, inbox: { ...s.inbox, imap_host: e.target.value } })} /></label>
                <label className="field"><span>App password {s.inbox.has_password && <span className="tag ok">saved</span>}</span>
                  <input type="password" autoComplete="off" placeholder={s.inbox.has_password ? "•••••••• (leave blank to keep)" : ""} value={inboxPw} onChange={(e) => setInboxPw(e.target.value)} /></label>
              </div>
            </fieldset>
            <fieldset className="onb-fs col">
              <legend>Password for job sites that need an account</legend>
              <p className="cap" style={{ margin: 0 }}>
                Workday and similar sites need an account per employer. The agent creates them with your inbox address and this password,
                then confirms them from the inbox. Use a password you don't use anywhere else. Some sites' terms forbid automated sign-ups.
              </p>
              <div className="field-grid">
                <label className="field"><span>Password {s.has_ats_password && <span className="tag ok">saved</span>}</span>
                  <input type="password" autoComplete="new-password" value={atsPw[0]} onChange={(e) => setAtsPw([e.target.value, atsPw[1]])} /></label>
                <label className="field"><span>Confirm password</span>
                  <input type="password" autoComplete="new-password" value={atsPw[1]} onChange={(e) => setAtsPw([atsPw[0], e.target.value])} /></label>
              </div>
            </fieldset>
          </>
        )}

        {step === 5 && (
          <>
            <h2 className="onb-h">Voluntary self-identification</h2>
            <p className="cap">Optional on every U.S. application, and never part of hiring decisions. "Decline" is always a valid answer.</p>
            <div className="field-grid">
              {[["gender", "Gender", [DECLINE, "Male", "Female", "Non-binary"]],
                ["race_ethnicity", "Race / ethnicity", [DECLINE, "Asian", "Black or African American", "Hispanic or Latino", "White", "Two or more races", "American Indian or Alaska Native", "Native Hawaiian or Other Pacific Islander"]],
                ["veteran_status", "Veteran status", [DECLINE, "I am not a protected veteran", "I identify as a protected veteran"]],
                ["disability_status", "Disability", ["I do not wish to answer", "No, I do not have a disability", "Yes, I have a disability"]]]
                .map(([k, label, opts]) => (
                  <label className="field" key={k as string}>
                    <span>{label as string}</span>
                    <select aria-label={label as string} value={a[k as string] || (opts as string[])[0]} onChange={(e) => set("application_answers", k as string, e.target.value)}>
                      {(opts as string[]).map((o) => <option key={o}>{o}</option>)}
                    </select>
                  </label>
                ))}
            </div>
          </>
        )}

        <div className="toolbar" style={{ marginTop: 20, marginBottom: 0 }}>
          {step > 0 && <button className="btn" onClick={() => setStep(step - 1)} disabled={busy}>Back</button>}
          <button className="btn primary" onClick={next} disabled={busy || (step === 0 && !c.has_profile)}>
            {busy ? "Saving…" : step === STEPS.length - 1 ? "Finish and see my jobs" : "Save and continue"}
          </button>
        </div>
      </div>
    </div>
  );
}

function YesNo({ label, value, onChange }: { label: string; value: unknown; onChange: (v: boolean) => void }) {
  return (
    <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
      <span>{label}</span>
      <div className="seg" role="radiogroup" aria-label={label}>
        <button type="button" role="radio" aria-checked={value === true} className={value === true ? "on" : ""} onClick={() => onChange(true)}>Yes</button>
        <button type="button" role="radio" aria-checked={value === false} className={value === false ? "on" : ""} onClick={() => onChange(false)}>No</button>
      </div>
    </fieldset>
  );
}
