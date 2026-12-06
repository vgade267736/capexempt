---
description: Build a full-stack feature by fanning out to the backend + frontend agents in parallel, then tester and reviewer
argument-hint: "<feature description>"
allowed-tools: Task, Read, Grep, Glob, Bash, Edit, Write
---

Deliver this feature end-to-end: **$ARGUMENTS**

Orchestrate the specialized subagents; don't do all the work inline.

1. **Plan the split (you, briefly).** Read the relevant code and decide the
   backend↔frontend contract — the exact API endpoint(s), query params, and JSON
   shape the two sides will agree on. Write that contract down; it's what keeps
   parallel agents in sync since each starts cold.

2. **Fan out in parallel.** In a single turn, dispatch both:
   - the **backend** agent — the `src/capexempt/` work (API endpoint, connector,
     pipeline, schema) implementing the agreed contract.
   - the **frontend** agent — the `web/` work (page, component, filter, map/chart)
     consuming that same contract.
   Give each the full contract and a precise brief. They edit disjoint directories
   (`src/` vs `web/`), so this is safe to run concurrently. If the feature needs
   shared/overlapping files, sequence those instead of parallelizing.

3. **Verify.** Once both return, run the **tester** agent to prove it works
   end-to-end (live backend checks + Playwright dashboard smoke test per
   `.claude/rules/testing.md`). Fix or re-dispatch on failure.

4. **Review.** Run the **reviewer** agent on the combined diff; address any
   correctness/security finding.

5. **Summarize** what each agent changed, what was verified, and what's left.
   Suggest `/ship` when it's green.
