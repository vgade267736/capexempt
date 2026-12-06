# Documentation rules

## README
- `README.md` is the source of truth for how the system works and *why*. When a
  change alters behavior a reader would care about — a new connector, a new
  discovery trick, a coverage shift, a new CLI command — update the relevant
  section in the same change.
- Keep its voice: explain the reasoning and the non-obvious failure modes (e.g.
  the `ms` identity-check bug, Workday's 404-vs-422 trick, Cornerstone's token
  handshake), not just a feature list.

## Code comments
- Comments state *why* — a constraint, an API quirk, a gotcha the next reader
  can't infer. Never narrate *what* the next line does.
- Match the density and tone of the surrounding file. Don't add comments that
  address the reviewer ("fixed the bug", "as requested") — they're noise once
  merged.

## CLI & commands
- New `jobsmith` subcommands get a one-line Typer help string that says what they do.
- Keep the Quick-start block in the README runnable and in the right order.

## Status honesty
When documenting coverage or capability, state real numbers and real limits
(which ATS platforms have connectors, which don't). Don't imply completeness that
isn't there.
