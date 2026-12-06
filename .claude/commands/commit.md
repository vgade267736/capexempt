---
description: Create a well-formed git commit following this repo's conventions
argument-hint: "[optional message or focus]"
allowed-tools: Bash(git*), Read, Grep
---

Create a commit for the current changes. Focus/message hint: `$ARGUMENTS`.

Follow the repo conventions:

1. Review what's changing: `git status` and `git diff` (staged + unstaged). Group
   related changes; don't commit unrelated work together.
2. **Never commit directly to `master`.** If the current branch is `master`,
   create a topic branch first (`git checkout -b <kebab-topic>`).
3. Stage deliberately (`git add <paths>`), not `git add -A` blindly — keep build
   artifacts (`out/`, `.next/`), `settings.local.json`, and secrets out.
4. Write a concise imperative subject and a body explaining *why* when it's not
   obvious. End the message with:

   ```
   Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>
   ```
5. Show the resulting `git log -1 --stat`. Do not push (there is no remote).

Only commit when the working state is coherent — if tests/verification haven't
been run for risky changes, say so.
