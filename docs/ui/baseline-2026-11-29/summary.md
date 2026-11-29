# UI baseline before the redo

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
| `/` | anonymous | 0 | 2 | 7 | 0 | 2 | 11 | 15 | 0 | 0.0000 |
| `/admin` | admin | 0 | 3 | 8 | 1 | 3 | 11 | 7 | 94 | 0.2012 |
| `/admin/invites` | admin | 0 | 1 | 3 | 1 | 1 | 12 | 13 | 0 | 0.2012 |
| `/alerts` (empty: the list route gives physicians no risk) | physician | 0 | 2 | 3 | 0 | 2 | 12 | 8 | 0 | 0.1283 |
| `/approvals` | physician | 0 | 6 | 0 | 1 | 6 | 12 | 25 | 0 | 0.5116 |
| `/dashboard` | physician | 0 | 0 | 2 | 0 | 0 | 12 | 7 | 0 | 0.1834 |
| `/dashboard/patients` | physician | 0 | 4 | 71 | 0 | 4 | 12 | 21 | 0 | 0.4291 |
| `/invite/accept` | anonymous | 0 | 1 | 0 | 0 | 1 | 12 | 3 | 0 | 0.0514 |
| `/notifications` | patient | 0 | 0 | 0 | 0 | 0 | 12 | 2 | 0 | 0.0117 |
| `/notifications/unsubscribe` | anonymous | 0 | 1 | 0 | 0 | 1 | 14 | 1 | 0 | 0.0058 |
| `/oversight` | admin | 0 | 1 | 0 | 2 | 1 | 12 | 7 | 0 | 0.2012 |
| `/patient/pt-0001` | physician | 0 | 2 | 8 | 0 | 2 | 12 | 9 | 65 | 0.1834 |
| `/portal` (redirects to the role home) | physician | 0 | 2 | 0 | 1 | 2 | 12 | 24 | 0 | 0.1080 |
| `/portal/admin` | admin | 0 | 2 | 0 | 0 | 2 | 12 | 9 | 0 | 0.2174 |
| `/portal/care-team` | physician | 0 | 2 | 0 | 1 | 2 | 12 | 24 | 0 | 0.1080 |
| `/portal/coordinator` | coordinator | 0 | 1 | 0 | 0 | 1 | 12 | 8 | 149 | 0.0421 |
| `/portal/patient` | patient | 0 | 2 | 0 | 0 | 1 | 12 | 12 | 0 | 0.0143 |
| `/portal/pharmacy` | pharmacist | 0 | 1 | 0 | 0 | 1 | 12 | 5 | 42 | 0.1596 |
| `/prescriptions` | pharmacist | 0 | 2 | 0 | 0 | 2 | 12 | 5 | 18 | 0.0864 |
| `/reset-password` | anonymous | 0 | 1 | 0 | 0 | 1 | 13 | 3 | 0 | 0.0000 |
| `/reset-password/confirm` | anonymous | 0 | 1 | 0 | 0 | 1 | 13 | 3 | 0 | 0.0439 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | 0 | 12 | 3 | 0 | 0.0000 |
| `/signup/complete` | anonymous | 0 | 1 | 0 | 0 | 1 | 12 | 10 | 0 | 0.5082 |
| `/signup/verify` | anonymous | 0 | 1 | 0 | 0 | 1 | 12 | 2 | 0 | 0.0170 |
| Totals (24 pages) | | 0 | 39 | 102 | 7 | 38 | 11 | 226 | 5 pages, max 149 | 0.5116 |

## Per page

### `/` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 7 / 0 | 2 | 11 | 15 of 15 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 2 / 7 / 0 | 2 | 11 | 15 of 15 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 2 / 7 / 0 | 2 | 11 | 15 of 15 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements), `landmark-one-main` (moderate, 1 element), `page-has-heading-one` (moderate, 1 element), `region` (moderate, 5 elements).

Screenshots: [375](screenshots/root-375.png), [768](screenshots/root-768.png), [1280](screenshots/root-1280.png).

### `/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 3 / 8 / 1 | 3 | 11 | 7 of 10 | 0 | 94 | 0.2012 (0.2012 to 0.2012) |
| 768 | 0 / 3 / 8 / 1 | 3 | 11 | 10 of 10 | 0 | 0 | 0.0466 (0.0466 to 0.0466) |
| 1280 | 0 / 3 / 8 / 1 | 3 | 11 | 10 of 10 | 0 | 0 | 0.0073 (0.0073 to 0.0073) |

axe rules failed at 1280 px: `color-contrast` (serious, 3 elements), `empty-table-header` (minor, 1 element), `heading-order` (moderate, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 6 elements).

Wider than 375 px: `table "ArchetypePatientsPositivesObservedMean p" (right edge 682px)`, `table "ArchetypeCountPercentageRepresentationex" (right edge 469px)`.

Screenshots: [375](screenshots/admin-375.png), [768](screenshots/admin-768.png), [1280](screenshots/admin-1280.png).

### `/admin/invites` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 3 / 1 | 1 | 12 | 13 of 13 | 0 | 0 | 0.2012 (0.2012 to 0.2012) |
| 768 | 0 / 1 / 3 / 1 | 1 | 12 | 13 of 13 | 0 | 0 | 0.0345 (0.0315 to 0.0345) |
| 1280 | 0 / 1 / 3 / 1 | 1 | 12 | 13 of 13 | 0 | 0 | 0.0057 (0.0057 to 0.0057) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element), `empty-table-header` (minor, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 2 elements).

Screenshots: [375](screenshots/admin-invites-375.png), [768](screenshots/admin-invites-768.png), [1280](screenshots/admin-invites-1280.png).

### `/alerts` as physician

Opened as `/alerts`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 3 / 0 | 2 | 12 | 8 of 10 | 0 | 0 | 0.1283 (0.1283 to 0.1301) |
| 768 | 0 / 2 / 3 / 0 | 2 | 12 | 10 of 10 | 0 | 0 | 0.0349 (0.0349 to 0.0358) |
| 1280 | 0 / 2 / 3 / 0 | 2 | 12 | 10 of 10 | 0 | 0 | 0.0131 (0.0032 to 0.0131) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements), `landmark-one-main` (moderate, 1 element), `region` (moderate, 2 elements).

Screenshots: [375](screenshots/alerts-375.png), [768](screenshots/alerts-768.png), [1280](screenshots/alerts-1280.png).

### `/approvals` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 6 / 0 / 1 | 6 | 12 | 25 of 25 | 1 | 0 | 0.5116 (0.5116 to 0.5116) |
| 768 | 0 / 6 / 0 / 1 | 6 | 12 | 25 of 25 | 1 | 0 | 0.2065 (0.1659 to 0.2065) |
| 1280 | 0 / 6 / 0 / 1 | 6 | 12 | 25 of 25 | 4 | 0 | 0.0580 (0.0371 to 0.0580) |

axe rules failed at 1280 px: `color-contrast` (serious, 6 elements), `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/approvals-375.png), [768](screenshots/approvals-768.png), [1280](screenshots/approvals-1280.png).

### `/dashboard` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 2 / 0 | 0 | 12 | 7 of 7 | 0 | 0 | 0.1834 (0.1834 to 0.2012) |
| 768 | 0 / 0 / 2 / 0 | 0 | 12 | 7 of 7 | 0 | 0 | 0.0825 (0.0825 to 0.0825) |
| 1280 | 0 / 0 / 2 / 0 | 0 | 12 | 7 of 7 | 0 | 0 | 0.0051 (0.0051 to 0.0051) |

axe rules failed at 1280 px: `landmark-one-main` (moderate, 1 element), `region` (moderate, 1 element).

Screenshots: [375](screenshots/dashboard-375.png), [768](screenshots/dashboard-768.png), [1280](screenshots/dashboard-1280.png).

### `/dashboard/patients` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 71 / 0 | 4 | 12 | 21 of 21 | 0 | 0 | 0.2055 (0.2055 to 0.6725) |
| 768 | 0 / 4 / 71 / 0 | 4 | 12 | 21 of 21 | 0 | 0 | 0.4291 (0.0991 to 0.4362) |
| 1280 | 0 / 4 / 71 / 0 | 4 | 12 | 21 of 21 | 0 | 0 | 0.1941 (0.1941 to 0.1941) |

axe rules failed at 1280 px: `color-contrast` (serious, 4 elements), `landmark-one-main` (moderate, 1 element), `region` (moderate, 70 elements).

Screenshots: [375](screenshots/dashboard-patients-375.png), [768](screenshots/dashboard-patients-768.png), [1280](screenshots/dashboard-patients-1280.png).

### `/invite/accept` as anonymous

Opened as `/invite/accept?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 12 | 3 of 3 | 0 | 0 | 0.0514 (0.0514 to 0.0514) |
| 768 | 0 / 1 / 0 / 0 | 1 | 12 | 3 of 3 | 0 | 0 | 0.0184 (0.0184 to 0.0184) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 12 | 3 of 3 | 0 | 0 | 0.0113 (0.0113 to 0.0113) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/invite-accept-375.png), [768](screenshots/invite-accept-768.png), [1280](screenshots/invite-accept-1280.png).

### `/notifications` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0117 (0.0117 to 0.0117) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0048 (0.0048 to 0.0048) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0029 (0.0029 to 0.0029) |

Screenshots: [375](screenshots/notifications-375.png), [768](screenshots/notifications-768.png), [1280](screenshots/notifications-1280.png).

### `/notifications/unsubscribe` as anonymous

Opened as `/notifications/unsubscribe?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 14 | 1 of 1 | 0 | 0 | 0.0058 (0.0058 to 0.0058) |
| 768 | 0 / 1 / 0 / 0 | 1 | 14 | 1 of 1 | 0 | 0 | 0.0019 (0.0019 to 0.0019) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 14 | 1 of 1 | 0 | 0 | 0.0012 (0.0012 to 0.0012) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/notifications-unsubscribe-375.png), [768](screenshots/notifications-unsubscribe-768.png), [1280](screenshots/notifications-unsubscribe-1280.png).

### `/oversight` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 2 | 1 | 12 | 7 of 9 | 0 | 0 | 0.2012 (0.2012 to 0.2012) |
| 768 | 0 / 1 / 0 / 2 | 1 | 12 | 7 of 9 | 0 | 0 | 0.0437 (0.0437 to 0.0437) |
| 1280 | 0 / 1 / 0 / 2 | 1 | 12 | 9 of 9 | 0 | 0 | 0.0072 (0.0072 to 0.0072) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element), `empty-table-header` (minor, 2 elements).

Screenshots: [375](screenshots/oversight-375.png), [768](screenshots/oversight-768.png), [1280](screenshots/oversight-1280.png).

### `/patient/pt-0001` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 8 / 0 | 2 | 12 | 9 of 16 | 1 | 65 | 0.1834 (0.1834 to 0.1834) |
| 768 | 0 / 2 / 8 / 0 | 2 | 12 | 9 of 16 | 1 | 0 | 0.0881 (0.0226 to 0.0881) |
| 1280 | 0 / 2 / 8 / 0 | 2 | 12 | 16 of 16 | 1 | 0 | 0.0070 (0.0070 to 0.0070) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements), `heading-order` (moderate, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 6 elements).

Wider than 375 px: `button.nav-link "Med Reminders" (right edge 447px)`, `button.nav-link "5-Year Analysis" (right edge 540px)`, `button.nav-link "Similar Patients" (right edge 630px)`.

Screenshots: [375](screenshots/patient-pt-0001-375.png), [768](screenshots/patient-pt-0001-768.png), [1280](screenshots/patient-pt-0001-1280.png).

### `/portal` as physician

Opened as `/portal`; it lands on `/portal/care-team`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.1080 (0.1080 to 0.1080) |
| 768 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.0414 (0.0414 to 0.0414) |
| 1280 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.0026 (0.0026 to 0.0026) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements), `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/portal-375.png), [768](screenshots/portal-768.png), [1280](screenshots/portal-1280.png).

### `/portal/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 0 | 2 | 12 | 9 of 9 | 0 | 0 | 0.2174 (0.2174 to 0.2174) |
| 768 | 0 / 2 / 0 / 0 | 2 | 12 | 9 of 9 | 0 | 0 | 0.0802 (0.0802 to 0.1806) |
| 1280 | 0 / 2 / 0 / 0 | 2 | 12 | 9 of 9 | 0 | 0 | 0.0449 (0.0449 to 0.0997) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements).

Screenshots: [375](screenshots/portal-admin-375.png), [768](screenshots/portal-admin-768.png), [1280](screenshots/portal-admin-1280.png).

### `/portal/care-team` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.1080 (0.1080 to 0.1080) |
| 768 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.0414 (0.0414 to 0.0414) |
| 1280 | 0 / 2 / 0 / 1 | 2 | 12 | 24 of 24 | 8 | 0 | 0.0026 (0.0026 to 0.0026) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements), `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/portal-care-team-375.png), [768](screenshots/portal-care-team-768.png), [1280](screenshots/portal-care-team-1280.png).

### `/portal/coordinator` as coordinator

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 12 | 8 of 8 | 0 | 149 | 0.0421 (0.0421 to 0.0421) |
| 768 | 0 / 1 / 0 / 0 | 1 | 12 | 8 of 8 | 0 | 0 | 0.0014 (0.0014 to 0.0014) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 12 | 8 of 8 | 0 | 0 | 0.0013 (0.0013 to 0.0013) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Wider than 375 px: `table "MRNNameContactUpcoming visitsPC-0000001A" (right edge 524px)`.

Screenshots: [375](screenshots/portal-coordinator-375.png), [768](screenshots/portal-coordinator-768.png), [1280](screenshots/portal-coordinator-1280.png).

### `/portal/patient` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 0 | 1 | 12 | 12 of 12 | 0 | 0 | 0.0143 (0.0143 to 0.0143) |
| 768 | 0 / 2 / 0 / 0 | 1 | 12 | 12 of 12 | 0 | 0 | 0.0014 (0.0014 to 0.0014) |
| 1280 | 0 / 2 / 0 / 0 | 1 | 12 | 12 of 12 | 0 | 0 | 0.0013 (0.0013 to 0.0013) |

axe rules failed at 1280 px: `aria-prohibited-attr` (serious, 1 element), `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/portal-patient-375.png), [768](screenshots/portal-patient-768.png), [1280](screenshots/portal-patient-1280.png).

### `/portal/pharmacy` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 12 | 5 of 13 | 0 | 42 | 0.1596 (0.1596 to 0.1596) |
| 768 | 0 / 1 / 0 / 0 | 1 | 12 | 5 of 13 | 0 | 0 | 0.0236 (0.0236 to 0.0236) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 12 | 13 of 13 | 0 | 0 | 0.0231 (0.0231 to 0.0231) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Wider than 375 px: `section.card "Medications and adherencePick a patient." (right edge 417px)`.

Screenshots: [375](screenshots/portal-pharmacy-375.png), [768](screenshots/portal-pharmacy-768.png), [1280](screenshots/portal-pharmacy-1280.png).

### `/prescriptions` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 2 / 0 / 0 | 2 | 12 | 5 of 6 | 0 | 18 | 0.0864 (0.0864 to 0.0864) |
| 768 | 0 / 2 / 0 / 0 | 2 | 12 | 5 of 6 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |
| 1280 | 0 / 2 / 0 / 0 | 2 | 12 | 5 of 6 | 0 | 0 | 0.0022 (0.0022 to 0.0022) |

axe rules failed at 1280 px: `color-contrast` (serious, 2 elements).

Wider than 375 px: `form.card "Prescription image (PNG or JPEG, up to 5" (right edge 393px)`, `p "Synthetic prescriptions only. The dose l" (right edge 393px)`.

Screenshots: [375](screenshots/prescriptions-375.png), [768](screenshots/prescriptions-768.png), [1280](screenshots/prescriptions-1280.png).

### `/reset-password` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/reset-password-375.png), [768](screenshots/reset-password-768.png), [1280](screenshots/reset-password-1280.png).

### `/reset-password/confirm` as anonymous

Opened as `/reset-password/confirm?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 0 | 0 | 0.0439 (0.0439 to 0.0439) |
| 768 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 0 | 0 | 0.0144 (0.0144 to 0.0144) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 13 | 3 of 3 | 0 | 0 | 0.0088 (0.0088 to 0.0088) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/reset-password-confirm-375.png), [768](screenshots/reset-password-confirm-768.png), [1280](screenshots/reset-password-confirm-1280.png).

### `/signup` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-375.png), [768](screenshots/signup-768.png), [1280](screenshots/signup-1280.png).

### `/signup/complete` as anonymous

Opened as `/signup/complete` with sessionStorage {"signup_token":"e2e-synthetic-token"}.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 12 | 10 of 10 | 1 | 0 | 0.5082 (0.5082 to 0.5082) |
| 768 | 0 / 1 / 0 / 0 | 1 | 12 | 10 of 10 | 1 | 0 | 0.1847 (0.1847 to 0.1847) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 12 | 10 of 10 | 1 | 0 | 0.1171 (0.1171 to 0.1171) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/signup-complete-375.png), [768](screenshots/signup-complete-768.png), [1280](screenshots/signup-complete-1280.png).

### `/signup/verify` as anonymous

Opened as `/signup/verify?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 0 / 0 | 1 | 12 | 2 of 2 | 1 | 0 | 0.0170 (0.0170 to 0.0170) |
| 768 | 0 / 1 / 0 / 0 | 1 | 12 | 2 of 2 | 1 | 0 | 0.0041 (0.0041 to 0.0041) |
| 1280 | 0 / 1 / 0 / 0 | 1 | 12 | 2 of 2 | 1 | 0 | 0.0025 (0.0025 to 0.0025) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element).

Screenshots: [375](screenshots/signup-verify-375.png), [768](screenshots/signup-verify-768.png), [1280](screenshots/signup-verify-1280.png).

