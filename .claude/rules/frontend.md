# Frontend rules (Next.js 14 / React / TypeScript)

Applies to everything under `web/`.

## Environment
- The `dashboard` service runs `npm run dev` with `./web` mounted, so source
  edits **hot-reload**. Rebuild (`docker compose build dashboard` +
  `up --renew-anon-volumes`) only when `web/package.json` changes — `node_modules`
  and `.next` are anonymous volumes.
- Confirm a route compiles via `docker compose logs dashboard` after a change.

## Data
- Read the backend through `getJSON<T>()` (`web/app/lib.ts`); never hardcode
  hosts. **Filter/search large lists server-side** — employer/job endpoints cap
  their results, so client-only filtering hides matches.
- Debounce free-text search inputs before firing a request.

## UI conventions
- Reuse existing components, class names, and the toolbar/table/card patterns in
  `web/app/`. Don't add a UI framework.
- Colors come from the validated palette tokens in `globals.css` and the
  `CATEGORY_COLOR`/`CATEGORY_LABEL` maps. **Leaflet/SVG can't read CSS custom
  properties** — resolve to hex via `getComputedStyle`.
- Everything is theme-aware (light/dark) and keyboard-accessible; label form
  controls (`aria-label` on bare selects).

## Leaflet map
- Keep scroll-wheel zoom on and OSM tiles. De-overlap co-located employers with a
  small deterministic jitter and cluster the full set. The markercluster plugin
  needs a global `window.L` set from Leaflet's default export **before** the
  plugin import (ESM dynamic import creates no global).
