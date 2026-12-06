---
description: Full ship flow — verify, review, commit, and open a PR (or stop cleanly at the last possible step)
argument-hint: "[topic/message]"
allowed-tools: Bash, Read, Edit, Grep, Glob, Task
---

Take the current work from "written" to "shipped". Topic: `$ARGUMENTS`.

Run these in order and **stop at the first that fails**, reporting why:

1. **Verify** — run the relevant checks per `/test` (`.claude/rules/testing.md`).
   Everything in Docker. Do not proceed on a failure.
2. **Review** — run `/review` (the reviewer subagent) on the changes. Fix any
   correctness/security finding before continuing; note anything deferred.
3. **Commit** — per `/commit`: branch off `master` first, stage deliberately,
   conventional message with the `Co-Authored-By: Claude Opus 4.8` trailer.
4. **PR** — per `/pr`, but only if a git remote exists. With no remote (current
   state), stop after the commit and report that the branch is ready to push once
   a remote is configured.

Summarize the final state: what was verified, what was reviewed/fixed, the commit,
and the PR URL (or the "ready to push" status).
