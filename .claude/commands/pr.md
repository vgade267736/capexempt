---
description: Open a pull request for the current branch with a clear summary and test notes
argument-hint: "[title]"
allowed-tools: Bash(git*), Bash(gh*), Read
---

Open a pull request for the current branch. Title hint: `$ARGUMENTS`.

1. Preconditions: not on `master` (branch first if so), changes committed, and a
   remote exists. **This repo currently has no remote** — if `git remote` is
   empty, stop and tell the user a PR can't be opened until one is added; offer to
   prepare the branch/commits instead.
2. Push the branch (`git push -u origin HEAD`).
3. Summarize the change from the actual diff (`git diff master...HEAD`): what and
   why, plus a **Test plan** listing the verification that was run (real commands
   and results — see `/test`).
4. Open it with `gh pr create`, ending the body with:

   ```
   🤖 Generated with [Claude Code](https://claude.com/claude-code)
   ```
5. Return the PR URL.
