# UI after the redo: pharmacy and coordinator homes

Generated 2026-11-29 by the Playwright audit in `frontend/e2e/`. Playwright 1.65.1, Chromium 159.0.8154.6 (headless, audio muted), axe-core 4.12.1, Next.js 15.5.19 production build (`next build` then `next start`).

Reproduce: `cd frontend && npm run e2e:baseline` (writes this folder) or `npm run e2e:audit` (prints the same table and writes to `frontend/e2e/.output/`, which git ignores).

## How each number is measured

- Every API call is answered by Playwright route interception from a fixed synthetic fixture for the page's role (`frontend/e2e/fixtures/`). The signed-in state is the one `lib/api.ts` `login()` writes: `token`, `role`, `name` and `demo` in localStorage. A call with no fixture route, a redirect away from the page or an uncaught page error fails the run.
- Viewports: 375 x 812, 768 x 1024, 1280 x 800 CSS px, device scale 1, locale en-US, time zone UTC. Each page loads in a fresh browser context, waits for network idle plus 1.5 s, then is measured and given a full-page screenshot.
- axe: `axe.run` with default rules (WCAG 2.x A and AA plus best practices). Columns count affected elements by impact, at 1280 px.
- Contrast fails: text elements (and form fields) whose WCAG contrast ratio is below 4.5:1, or 3:1 for text of 24 px and up or 18.66 px bold and up. The background is the composite of ancestor background colors; text over a background image or gradient is skipped and counted as unknown in results.json. Disabled controls are exempt. Counted at 1280 px.
- Min font px: the smallest computed font size of any visible text, at any of the three widths (SVG chart labels included).
- Tap < 44 px: visible links, buttons, form fields and other focusable or clickable elements whose box is under 44 px wide or tall, at 375 px. Inline text links count too. The per-page tables also give the 24 px (WCAG 2.2 AA) count.
- Overflow px @375: how far the document is wider than the 375 px viewport (0 means no horizontal scroll).
- CLS: cumulative layout shift from a PerformanceObserver installed before load (largest session window, as Chrome reports it), measured to the end of the settle wait. API responses wait a fixed 300 ms so data lands after the first paint. Shift still depends on which frame each response lands in, so every page and width is loaded 3 times and the median is kept; the per-page tables give the range. The overview shows the largest median of the three widths. Between two runs of this harness some pages moved by up to about 0.2 (for example `/dashboard/patients` at 1280 px), so treat smaller CLS differences as noise.

Full per-page detail (failing contrast samples with colors, small tap targets, overflowing elements, axe rules) is in `results.json`.

## Overview

| Page | Role | axe critical | axe serious | axe moderate | axe minor | Contrast fails | Min font px | Tap < 44 px | Overflow px @375 | CLS median (worst width) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/portal/coordinator` | coordinator | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.1791 |
| `/portal/pharmacy` | pharmacist | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.2555 |
| Totals (2 pages) | | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 pages, max 0 | 0.2555 |

## Per page

### `/portal/coordinator` as coordinator

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 12 | 0 | 0 | 0.1791 (0.1791 to 0.1791) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 12 | 0 | 0 | 0.0056 (0.0056 to 0.0056) |

Screenshots: [375](screenshots/portal-coordinator-375.png), [768](screenshots/portal-coordinator-768.png), [1280](screenshots/portal-coordinator-1280.png).

### `/portal/pharmacy` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0254 (0.0254 to 0.0254) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.2555 (0.2555 to 0.2555) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0040 (0.0040 to 0.0040) |

Screenshots: [375](screenshots/portal-pharmacy-375.png), [768](screenshots/portal-pharmacy-768.png), [1280](screenshots/portal-pharmacy-1280.png).

