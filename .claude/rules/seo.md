# SEO / web-quality rules

capexempt is an internal, localhost dashboard today, so this is really
**front-end web quality** — the correctness/accessibility/performance work that
also *is* SEO if a page is ever made public. Don't manufacture keyword or
marketing work the project doesn't need.

## Metadata
- Every route sets accurate Next.js `metadata` (unique title + description). No
  empty or duplicate `<title>`.

## Semantic & accessible markup
- Headings in order; `<button>` for actions and `<a>`/`Link` for navigation;
  `<table>` for tabular data; every form control labelled (`aria-label` on bare
  selects, as on the registry/map filters); `alt` on images.
- Identity is never color-only: charts and the map carry a legend and text
  labels. Contrast passes; focus states are visible; dark mode is deliberate.

## Performance / Core Web Vitals
- Avoid layout shift when data loads (reserve space, show a loading state).
- Keep the ~2,400-marker map responsive via clustering + chunked loading; size
  images; don't ship needless client JS.

## Verify with signals
When auditing, use Lighthouse/headless Chromium against `http://dashboard:3000`
and report concrete metrics, not impressions.
