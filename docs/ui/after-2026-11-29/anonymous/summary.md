# Anonymous pages after the redo

Generated 2026-11-29 by the Playwright audit in `frontend/e2e/`. Playwright 1.65.1, Chromium 159.0.8154.6 (headless, audio muted), axe-core 4.12.1, Next.js 15.5.19 production build (`next build` then `next start`).

Reproduce: `cd frontend && E2E_OUT=../docs/ui/after-2026-11-29/anonymous E2E_TITLE="Anonymous pages after the redo" npm run e2e:audit -- -g "as anonymous"`. This copy keeps only the seven pages of this group (the run also audits `/notifications/unsubscribe`, which belongs to another group) and only the 375 and 1280 px screenshots; the before numbers and screenshots are in [../../baseline-2026-11-29](../../baseline-2026-11-29/summary.md).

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
| `/` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0137 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | 0 | 16 | 0 | 0 | 0.0000 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0096 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0017 |
| Totals (7 pages) | | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 pages, max 0 | 0.0137 |

## Per page

### `/` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/root-375.png), [1280](screenshots/root-1280.png).

### `/invite/accept` as anonymous

Opened as `/invite/accept?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0137 (0.0137 to 0.0137) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0042 (0.0042 to 0.0042) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0026 (0.0026 to 0.0026) |

Screenshots: [375](screenshots/invite-accept-375.png), [1280](screenshots/invite-accept-1280.png).

### `/reset-password` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/reset-password-375.png), [1280](screenshots/reset-password-1280.png).

### `/reset-password/confirm` as anonymous

Opened as `/reset-password/confirm?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0096 (0.0096 to 0.0096) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0044 (0.0044 to 0.0044) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0027 (0.0027 to 0.0027) |

Screenshots: [375](screenshots/reset-password-confirm-375.png), [1280](screenshots/reset-password-confirm-1280.png).

### `/signup` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-375.png), [1280](screenshots/signup-1280.png).

### `/signup/complete` as anonymous

Opened as `/signup/complete` with sessionStorage {"signup_token":"e2e-synthetic-token"}.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-complete-375.png), [1280](screenshots/signup-complete-1280.png).

### `/signup/verify` as anonymous

Opened as `/signup/verify?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0017 (0.0017 to 0.0017) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0007 (0.0007 to 0.0007) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0004 (0.0004 to 0.0004) |

Screenshots: [375](screenshots/signup-verify-375.png), [1280](screenshots/signup-verify-1280.png).

