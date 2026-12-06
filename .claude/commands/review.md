---
description: Review the current changes for correctness, cost traps, and convention fit before shipping
argument-hint: "[base branch or commit range, default working changes]"
allowed-tools: Bash(git*), Read, Grep, Glob, Task
---

Review the changes in scope: `$ARGUMENTS` (default: uncommitted working changes;
otherwise the given range/base branch).

Delegate to the **reviewer** subagent (`.claude/agents/reviewer.md`) so the review
runs with a focused, read-only context. Give it the diff to review and ask for a
ranked list of findings (most-severe first) with `file:line` references and a
concrete trigger→wrong-result for each.

Pay special attention to this codebase's recurring risks: connectors parsing
guessed (vs. verified) API shapes, unbounded pagination, un-identity-checked
endpoints, ungated per-posting description fetches, schema changes missing an
idempotent `ALTER`, and client-side filtering of capped lists.

Relay the findings verbatim, then note which you'd fix before shipping.
