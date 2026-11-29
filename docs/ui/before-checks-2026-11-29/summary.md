# Rule checks before the page redo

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
| `/` | anonymous | 0 | 0 | 1 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/admin` | admin | 0 | 1 | 10 | 1 | 1 | 11 | 0 | 94 | 0.2162 |
| `/admin/invites` | admin | 0 | 0 | 5 | 1 | 0 | 13 | 6 | 0 | 0.1751 |
| `/alerts` (empty: the list route gives physicians no risk) | physician | 0 | 0 | 5 | 0 | 0 | 13 | 1 | 0 | 0.0855 |
| `/approvals` | physician | 0 | 0 | 2 | 1 | 0 | 12 | 18 | 0 | 0.2918 |
| `/dashboard` | physician | 0 | 0 | 4 | 0 | 0 | 13 | 0 | 0 | 0.1858 |
| `/dashboard/patients` | physician | 0 | 0 | 73 | 0 | 0 | 12 | 14 | 0 | 0.4638 |
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | 0 | 12 | 3 | 0 | 0.0532 |
| `/notifications` | patient | 0 | 0 | 0 | 0 | 0 | 12 | 2 | 0 | 0.0112 |
| `/notifications/unsubscribe` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 1 | 0 | 0.0058 |
| `/oversight` | admin | 0 | 0 | 2 | 2 | 0 | 12 | 0 | 0 | 0.2151 |
| `/patient/pt-0001` | physician | 0 | 0 | 10 | 0 | 0 | 12 | 2 | 65 | 0.1984 |
| `/portal` (redirects to the role home) | physician | 0 | 0 | 0 | 1 | 0 | 12 | 17 | 0 | 0.1111 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 0 | 13 | 2 | 0 | 0.1735 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 1 | 0 | 12 | 17 | 0 | 0.1111 |
| `/portal/coordinator` | coordinator | 0 | 0 | 0 | 0 | 0 | 12 | 4 | 137 | 0.0745 |
| `/portal/patient` | patient | 0 | 1 | 1 | 0 | 0 | 14 | 0 | 0 | 0.0062 |
| `/portal/pharmacy` | pharmacist | 0 | 0 | 0 | 0 | 0 | 13 | 2 | 50 | 0.1499 |
| `/prescriptions` | pharmacist | 0 | 0 | 2 | 0 | 0 | 12 | 1 | 61 | 0.1110 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | 0 | 13 | 3 | 0 | 0.0000 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | 0 | 13 | 3 | 0 | 0.0451 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | 0 | 12 | 3 | 0 | 0.0000 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | 0 | 12 | 8 | 0 | 0.5220 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | 0 | 12 | 2 | 0 | 0.0169 |
| Totals (24 pages) | | 0 | 2 | 115 | 7 | 1 | 11 | 109 | 5 pages, max 137 | 0.5220 |

## Rule checks C1 to C18

Our own checks from `docs/ui/rules.md`, counted per page (the number of findings; `-` means not applicable). They report only and do not fail the run yet. Details per page are below and in `results.json` (`checks`, `ruleCounts`, `denied`).

- C1 axe WCAG A and AA: axe-core run with only the WCAG 2.0, 2.1 and 2.2 A and AA tags at 1280 px; elements with a violation, all impacts.
- C2 PHI leak: Every mocked response the page got (except /auth/me) and the whole DOM (hidden text and attribute values included) at 1280 px, against the role's forbidden fields (FIELD_GROUPS from backend/app/services/visibility.py minus the role's field groups; a key with a null or empty value is not a leak) and seeded patient last names and emails the role may not see. Count of findings.
- C3 Forbidden actions present: Buttons and links whose name starts with an action the role lacks the permission for (approve, reject, modify, flag for review, invite staff, add patient, schedule, prescribe, sign or discontinue; see e2e/rbac.ts). Disabled ones count.
- C4 Disabled without reason: Visible disabled controls with no aria-describedby text and no text right after them.
- C5 Role indicator: Missing items: role label or user name not in the header; on admin pages, no "De-identified view" text. Not run signed out.
- C6 Denied routes: Each route in FORBIDDEN_ROUTES (e2e/rbac.ts) opened directly by each role that may not use it. Passes on a redirect away or a heading containing "not available" with a link to the role home, and no forbidden data served or shown. Count of failing role visits.
- C7 Targets under 44 px: Like "Tap < 44 px" at 375 px, but links inside running text are left out.
- C8 Focus indicator: Tab through up to 40 stops at 1280 px; stops with no outline of 2 px or more and no box-shadow ring with a spread of 2 px or more (checked at once, then again after 250 ms).
- C9 Motion under reduced motion: Page loaded with prefers-reduced-motion: reduce; elements with an animation or transition longer than 0.01 s, loaders (role=progressbar, spin or loader classes) excepted.
- C10 Style tells: Elements with transition: all (non-zero duration), background-clip: text, backdrop-filter, or an infinite animation that is not a loader.
- C11 Token drift: Distinct computed colors (text, background, visible borders, SVG fill and stroke) that match no --color-* token of the current theme.
- C12 Form error flow: First form with a text field, submitted as loaded: failed items among submit enabled at rest, error summary with links to fields, aria-invalid on a field, title starting with "Error:", focus moved off the submit button. Blank when the page has no such form.
- C13 Tables: Per table: missing caption, th without scope, body rows whose first cell is not a th, numeric cells not right-aligned (one issue per kind per table).
- C14 Headings, lang, title: One each for: not exactly one h1, every skipped heading level, no lang on html, a title shared with another route.
- C15 Reflow: Horizontal scroll at 320 x 640 and at 1280 x 800 with 200% zoom (a 640 x 400 CSS viewport): 0, 1 or 2.
- C16 Alerts: Visible alert banners (role=alert or the Alert component) above 2, at 1280 px.
- C17 PHI in URLs or title: Seeded patient names and emails in any page or request URL of the visit, or in the title.
- C18 Emoji and placeholder labels: Emoji in nav and buttons, and fields with a placeholder but no label element or aria-labelledby.

| Page | Role | C1 | C2 | C3 | C4 | C5 | C6 | C7 | C8 | C9 | C10 | C11 | C12 | C13 | C14 | C15 | C16 | C17 | C18 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 2 | 0 | 0 | 0 | 0 |
| `/admin` | admin | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | - | 8 | 2 | 1 | 0 | 0 | 0 |
| `/admin/invites` | admin | 0 | 0 | 0 | 0 | 1 | 0 | 6 | 0 | 0 | 0 | 0 | 3 | 3 | 1 | 0 | 0 | 0 | 0 |
| `/alerts` | physician | 0 | 0 | 0 | 0 | 0 | 4 | 1 | 0 | 0 | 0 | 0 | - | 0 | 1 | 0 | 0 | 0 | 2 |
| `/approvals` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 17 | 0 | 0 | 0 | 1 | - | 2 | 1 | 0 | 0 | 0 | 0 |
| `/dashboard` | physician | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | - | 0 | 1 | 0 | 0 | 0 | 0 |
| `/dashboard/patients` | physician | 0 | 0 | 0 | 1 | 0 | 5 | 14 | 0 | 0 | 0 | 0 | - | 4 | 1 | 0 | 0 | 0 | 1 |
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | - | - | 3 | 0 | 0 | 0 | 0 | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| `/notifications` | patient | 0 | 0 | 0 | 0 | 1 | 5 | 2 | 0 | 0 | 0 | 0 | - | 0 | 1 | 0 | 0 | 0 | 0 |
| `/notifications/unsubscribe` | anonymous | 0 | 0 | 0 | 0 | - | - | 1 | 0 | 0 | 0 | 0 | - | 0 | 1 | 0 | 0 | 0 | 0 |
| `/oversight` | admin | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 7 | 1 | 0 | 0 | 0 | 0 |
| `/patient/pt-0001` | physician | 0 | 0 | 0 | 0 | 0 | 2 | 1 | 0 | 0 | 0 | 0 | - | 0 | 2 | 1 | 0 | 0 | 0 |
| `/portal` | physician | 0 | 0 | 0 | 0 | 0 | - | 17 | 0 | 0 | 0 | 0 | - | 4 | 1 | 1 | 0 | 0 | 0 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 1 | 4 | 2 | 0 | 0 | 0 | 0 | - | 8 | 1 | 0 | 0 | 0 | 0 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 0 | 0 | 4 | 17 | 0 | 0 | 0 | 0 | - | 4 | 1 | 1 | 0 | 0 | 0 |
| `/portal/coordinator` | coordinator | 0 | 0 | 0 | 0 | 0 | 4 | 4 | 2 | 0 | 0 | 0 | - | 3 | 1 | 1 | 0 | 0 | 0 |
| `/portal/patient` | patient | 1 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 0 | 0 | - | 1 | 1 | 0 | 0 | 0 | 0 |
| `/portal/pharmacy` | pharmacist | 0 | 0 | 0 | 0 | 0 | 4 | 2 | 0 | 0 | 0 | 0 | - | 4 | 1 | 1 | 0 | 0 | 0 |
| `/prescriptions` | pharmacist | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 4 | 0 | 1 | 1 | 0 | 0 | 0 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | - | - | 3 | 0 | 0 | 0 | 0 | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | - | - | 3 | 0 | 0 | 0 | 0 | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| `/signup` | anonymous | 0 | 0 | 0 | 1 | - | - | 3 | 0 | 0 | 0 | 0 | 5 | 0 | 1 | 0 | 0 | 0 | 0 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | - | - | 8 | 0 | 0 | 0 | 0 | 3 | 0 | 1 | 0 | 0 | 0 | 0 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | - | - | 2 | 0 | 0 | 0 | 0 | - | 0 | 1 | 0 | 0 | 0 | 0 |
| Total | | 2 | 0 | 0 | 2 | 4 | 37 | 107 | 2 | 0 | 0 | 1 | 28 | 48 | 27 | 7 | 0 | 0 | 3 |
| Pages failing | | 2 | 0 | 0 | 2 | 4 | 10 | 19 | 1 | 0 | 0 | 1 | 8 | 11 | 24 | 7 | 0 | 0 | 2 |

### Denied routes (C6)

| Role | Route | Outcome | Lands on | Problems |
| --- | --- | --- | --- | --- |
| admin | `/alerts` | no denied state | `/alerts` | no denied state |
| admin | `/approvals` | redirect | `/oversight` | none |
| admin | `/dashboard/patients` | no denied state | `/dashboard/patients` | no denied state |
| admin | `/notifications` | no denied state | `/notifications` | no denied state |
| admin | `/patient/pt-0001` | no denied state | `/patient/pt-0001` | no denied state |
| admin | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| admin | `/portal/coordinator` | message without heading | `/portal/coordinator` | message without heading |
| admin | `/portal/patient` | message without heading | `/portal/patient` | message without heading |
| admin | `/portal/pharmacy` | message without heading | `/portal/pharmacy` | message without heading |
| admin | `/prescriptions` | redirect | `/dashboard` | none |
| anonymous | `/admin` | redirect | `/` | none |
| anonymous | `/admin/invites` | redirect | `/` | none |
| anonymous | `/alerts` | redirect | `/` | none |
| anonymous | `/approvals` | redirect | `/` | none |
| anonymous | `/dashboard` | redirect | `/` | none |
| anonymous | `/dashboard/patients` | no denied state | `/dashboard/patients` | no denied state |
| anonymous | `/notifications` | no denied state | `/notifications` | no denied state |
| anonymous | `/oversight` | redirect | `/` | none |
| anonymous | `/patient/pt-0001` | redirect | `/` | none |
| anonymous | `/portal/admin` | redirect | `/` | none |
| anonymous | `/portal/care-team` | redirect | `/` | none |
| anonymous | `/portal/coordinator` | redirect | `/` | none |
| anonymous | `/portal/patient` | redirect | `/` | none |
| anonymous | `/portal/pharmacy` | redirect | `/` | none |
| anonymous | `/prescriptions` | redirect | `/` | none |
| coordinator | `/admin` | redirect | `/dashboard` | none |
| coordinator | `/admin/invites` | redirect | `/dashboard` | none |
| coordinator | `/alerts` | no denied state | `/alerts` | no denied state |
| coordinator | `/dashboard/patients` | no denied state | `/dashboard/patients` | no denied state |
| coordinator | `/notifications` | no denied state | `/notifications` | no denied state |
| coordinator | `/oversight` | redirect | `/dashboard` | none |
| coordinator | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| coordinator | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| coordinator | `/portal/patient` | message without heading | `/portal/patient` | message without heading |
| coordinator | `/portal/pharmacy` | message without heading | `/portal/pharmacy` | message without heading |
| coordinator | `/prescriptions` | redirect | `/dashboard` | none |
| patient | `/admin` | redirect | `/dashboard` | none |
| patient | `/admin/invites` | redirect | `/dashboard` | none |
| patient | `/alerts` | no denied state | `/alerts` | no denied state |
| patient | `/approvals` | redirect | `/dashboard` | none |
| patient | `/dashboard` | no denied state | `/dashboard` | no denied state |
| patient | `/dashboard/patients` | no denied state | `/dashboard/patients` | no denied state |
| patient | `/oversight` | redirect | `/dashboard` | none |
| patient | `/patient/pt-0001` | no denied state | `/patient/pt-0001` | no denied state |
| patient | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| patient | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| patient | `/portal/coordinator` | message without heading | `/portal/coordinator` | message without heading |
| patient | `/portal/pharmacy` | message without heading | `/portal/pharmacy` | message without heading |
| patient | `/prescriptions` | redirect | `/dashboard` | none |
| pharmacist | `/admin` | redirect | `/dashboard` | none |
| pharmacist | `/admin/invites` | redirect | `/dashboard` | none |
| pharmacist | `/alerts` | no denied state | `/alerts` | no denied state |
| pharmacist | `/approvals` | redirect | `/dashboard` | none |
| pharmacist | `/dashboard/patients` | no denied state | `/dashboard/patients` | no denied state |
| pharmacist | `/notifications` | no denied state | `/notifications` | no denied state |
| pharmacist | `/oversight` | redirect | `/dashboard` | none |
| pharmacist | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| pharmacist | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| pharmacist | `/portal/coordinator` | message without heading | `/portal/coordinator` | message without heading |
| pharmacist | `/portal/patient` | message without heading | `/portal/patient` | message without heading |
| physician | `/admin` | redirect | `/dashboard` | none |
| physician | `/admin/invites` | redirect | `/dashboard` | none |
| physician | `/notifications` | no denied state | `/notifications` | no denied state |
| physician | `/oversight` | redirect | `/dashboard` | none |
| physician | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| physician | `/portal/coordinator` | message without heading | `/portal/coordinator` | message without heading |
| physician | `/portal/patient` | message without heading | `/portal/patient` | message without heading |
| physician | `/portal/pharmacy` | message without heading | `/portal/pharmacy` | message without heading |

## Per page

### `/` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 1 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 1 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 1 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

axe rules failed at 1280 px: `page-has-heading-one` (moderate, 1 element).

Screenshots: [375](screenshots/root-375.png), [768](screenshots/root-768.png), [1280](screenshots/root-1280.png).

Rule checks with findings:

- C12 Form error flow (4): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`, and 1 more
- C14 Headings, lang, title (2): `0 h1`, `title "PredictiveCare"`

### `/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 10 / 1 | 1 | 11 | 0 of 6 | 0 | 94 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 1 / 10 / 1 | 1 | 11 | 3 of 12 | 0 | 0 | 0.2162 (0.2162 to 0.2162) |
| 1280 | 0 / 1 / 10 / 1 | 1 | 11 | 3 of 12 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

axe rules failed at 1280 px: `color-contrast` (serious, 1 element), `empty-table-header` (minor, 1 element), `heading-order` (moderate, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 7 elements), `skip-link` (moderate, 1 element).

Wider than 375 px: `table "ArchetypePatientsPositivesObservedMean p" (right edge 682px)`, `table "ArchetypeCountPercentageRepresentationex" (right edge 469px)`.

Screenshots: [375](screenshots/admin-375.png), [768](screenshots/admin-768.png), [1280](screenshots/admin-1280.png).

Rule checks with findings:

- C1 axe WCAG A and AA (1): `color-contrast (serious, 1)`
- C5 Role indicator (1): `no "De-identified view" banner`
- C13 Tables (8): `table 1: no caption`, `table 1: 10 th without scope`, `table 1: 5 rows whose first cell is not a th`, and 5 more
- C14 Headings, lang, title (2): `h1 to h3 "Fairness Overview"`, `title "PredictiveCare"`
- C15 Reflow (1): `149 px at 320`, `0 px at 200% zoom`

### `/admin/invites` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 5 / 1 | 0 | 13 | 6 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 5 / 1 | 0 | 13 | 6 of 15 | 0 | 0 | 0.1751 (0.1609 to 0.1751) |
| 1280 | 0 / 0 / 5 / 1 | 0 | 13 | 6 of 15 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

axe rules failed at 1280 px: `empty-table-header` (minor, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 3 elements), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/admin-invites-375.png), [768](screenshots/admin-invites-768.png), [1280](screenshots/admin-invites-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`
- C7 Targets under 44 px (6): `input#invite-email 270x42`, `select#invite-role "physiciannursepharmacistcoordinator" 270x40`, `input#invite-mrns "PC-0000001, PC-0000002" 270x42`, and 3 more
- C12 Form error flow (3): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`
- C13 Tables (3): `table 1: no caption`, `table 1: 6 th without scope`, `table 1: 2 rows whose first cell is not a th`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/alerts` as physician

Opened as `/alerts`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 5 / 0 | 0 | 13 | 1 of 6 | 0 | 0 | 0.0025 (0.0025 to 0.0025) |
| 768 | 0 / 0 / 5 / 0 | 0 | 13 | 3 of 12 | 0 | 0 | 0.0855 (0.0855 to 0.0867) |
| 1280 | 0 / 0 / 5 / 0 | 0 | 13 | 3 of 12 | 0 | 0 | 0.0109 (0.0057 to 0.0109) |

axe rules failed at 1280 px: `landmark-one-main` (moderate, 1 element), `region` (moderate, 3 elements), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/alerts-375.png), [768](screenshots/alerts-768.png), [1280](screenshots/alerts-1280.png).

Rule checks with findings:

- C6 Denied routes (4): `admin: no denied state`, `coordinator: no denied state`, `patient: no denied state`, and 1 more
- C7 Targets under 44 px (1): `button.btn.btn-primary "All" 44x53`
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C18 Emoji and placeholder labels (2): `emoji in button.btn.btn-secondary "🔴 High"`, `emoji in button.btn.btn-secondary "🟡 Moderate"`

### `/approvals` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 2 / 1 | 0 | 12 | 18 of 21 | 1 | 0 | 0.1104 (0.1104 to 0.1104) |
| 768 | 0 / 0 / 2 / 1 | 0 | 12 | 18 of 27 | 1 | 0 | 0.2918 (0.2296 to 0.2918) |
| 1280 | 0 / 0 / 2 / 1 | 0 | 12 | 18 of 27 | 4 | 0 | 0.0352 (0.0352 to 0.1370) |

axe rules failed at 1280 px: `empty-table-header` (minor, 1 element), `region` (moderate, 1 element), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/approvals-375.png), [768](screenshots/approvals-768.png), [1280](screenshots/approvals-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (17): `select "pendingapprovedmodifiedrejecteddecidedal" 118x40`, `select "Allfollow uptelehealthmedication review" 184x40`, `select "Aller visit 30dcare need 30dcare need 90" 157x40`, and 7 more
- C11 Token drift (1): `rgb(249, 115, 22) x1`
- C13 Tables (2): `table 1: no caption`, `table 1: 3 rows whose first cell is not a th`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/dashboard` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 4 / 0 | 0 | 13 | 0 of 3 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 4 / 0 | 0 | 13 | 0 of 9 | 0 | 0 | 0.1858 (0.1858 to 0.1944) |
| 1280 | 0 / 0 / 4 / 0 | 0 | 13 | 0 of 9 | 0 | 0 | 0.0045 (0.0045 to 0.0045) |

axe rules failed at 1280 px: `landmark-one-main` (moderate, 1 element), `region` (moderate, 2 elements), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/dashboard-375.png), [768](screenshots/dashboard-768.png), [1280](screenshots/dashboard-1280.png).

Rule checks with findings:

- C6 Denied routes (1): `patient: no denied state`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/dashboard/patients` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 73 / 0 | 0 | 12 | 14 of 17 | 0 | 0 | 0.0368 (0.0368 to 0.0467) |
| 768 | 0 / 0 / 73 / 0 | 0 | 12 | 14 of 23 | 0 | 0 | 0.4638 (0.1688 to 0.4707) |
| 1280 | 0 / 0 / 73 / 0 | 0 | 12 | 14 of 23 | 0 | 0 | 0.0434 (0.0434 to 0.0488) |

axe rules failed at 1280 px: `landmark-one-main` (moderate, 1 element), `region` (moderate, 71 elements), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/dashboard-patients-375.png), [768](screenshots/dashboard-patients-768.png), [1280](screenshots/dashboard-patients-1280.png).

Rule checks with findings:

- C4 Disabled without reason (1): `button.btn.btn-secondary "Next →"`
- C6 Denied routes (5): `admin: no denied state`, `anonymous: no denied state`, `coordinator: no denied state`, and 2 more
- C7 Targets under 44 px (14): `input "Search by name or patient ID..." 312x42`, `select "All Archetypesexcellentgoodmoderatepoore" 157x40`, `select "NameAgeBMISDOH Risks" 137x40`, and 7 more
- C13 Tables (4): `table 1: no caption`, `table 1: 9 th without scope`, `table 1: 8 rows whose first cell is not a th`, and 1 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C18 Emoji and placeholder labels (1): `no visible label: input "Search by name or patient ID..."`

### `/invite/accept` as anonymous

Opened as `/invite/accept?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 0 | 0 | 0.0532 (0.0532 to 0.0532) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 0 | 0 | 0.0199 (0.0199 to 0.0199) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 0 | 0 | 0.0122 (0.0122 to 0.0122) |

Screenshots: [375](screenshots/invite-accept-375.png), [768](screenshots/invite-accept-768.png), [1280](screenshots/invite-accept-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (3): `input#invite-password 286x42`, `input#invite-repeat 286x42`, `button.btn.btn-primary "Create account" 286x37`
- C12 Form error flow (3): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/notifications` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0112 (0.0112 to 0.0112) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0048 (0.0048 to 0.0048) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 2 | 0 | 0.0029 (0.0029 to 0.0029) |

Screenshots: [375](screenshots/notifications-375.png), [768](screenshots/notifications-768.png), [1280](screenshots/notifications-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no header`
- C6 Denied routes (5): `admin: no denied state`, `anonymous: no denied state`, `coordinator: no denied state`, and 2 more
- C7 Targets under 44 px (2): `input 13x13`, `input 13x13`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/notifications/unsubscribe` as anonymous

Opened as `/notifications/unsubscribe?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 1 of 1 | 0 | 0 | 0.0058 (0.0058 to 0.0058) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 1 of 1 | 0 | 0 | 0.0020 (0.0020 to 0.0020) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 1 of 1 | 0 | 0 | 0.0012 (0.0012 to 0.0012) |

Screenshots: [375](screenshots/notifications-unsubscribe-375.png), [768](screenshots/notifications-unsubscribe-768.png), [1280](screenshots/notifications-unsubscribe-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (1): `button.btn.btn-primary "Unsubscribe" 318x37`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/oversight` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 2 / 2 | 0 | 12 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 2 / 2 | 0 | 12 | 0 of 11 | 0 | 0 | 0.2151 (0.2151 to 0.2151) |
| 1280 | 0 / 0 / 2 / 2 | 0 | 12 | 2 of 11 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

axe rules failed at 1280 px: `empty-table-header` (minor, 2 elements), `region` (moderate, 1 element), `skip-link` (moderate, 1 element).

Screenshots: [375](screenshots/oversight-375.png), [768](screenshots/oversight-768.png), [1280](screenshots/oversight-1280.png).

Rule checks with findings:

- C13 Tables (7): `table 1: no caption`, `table 1: 2 rows whose first cell is not a th`, `table 2: no caption`, and 4 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/patient/pt-0001` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 10 / 0 | 0 | 12 | 2 of 12 | 1 | 65 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 10 / 0 | 0 | 12 | 2 of 18 | 1 | 0 | 0.1984 (0.1984 to 0.1984) |
| 1280 | 0 / 0 / 10 / 0 | 0 | 12 | 9 of 18 | 1 | 0 | 0.0045 (0.0045 to 0.0045) |

axe rules failed at 1280 px: `heading-order` (moderate, 1 element), `landmark-one-main` (moderate, 1 element), `region` (moderate, 7 elements), `skip-link` (moderate, 1 element).

Wider than 375 px: `button.nav-link "Med Reminders" (right edge 447px)`, `button.nav-link "5-Year Analysis" (right edge 540px)`, `button.nav-link "Similar Patients" (right edge 630px)`.

Screenshots: [375](screenshots/patient-pt-0001-375.png), [768](screenshots/patient-pt-0001-768.png), [1280](screenshots/patient-pt-0001-1280.png).

Rule checks with findings:

- C6 Denied routes (2): `admin: no denied state`, `patient: no denied state`
- C7 Targets under 44 px (1): `button.btn.btn-secondary "← Back" 78x36`
- C14 Headings, lang, title (2): `h1 to h3 "Diagnoses"`, `title "PredictiveCare"`
- C15 Reflow (1): `120 px at 320`, `0 px at 200% zoom`

### `/portal` as physician

Opened as `/portal`; it lands on `/portal/care-team`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 20 | 8 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 26 | 8 | 0 | 0.1111 (0.1111 to 0.1111) |
| 1280 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 26 | 8 | 0 | 0.0045 (0.0045 to 0.0045) |

axe rules failed at 1280 px: `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/portal-375.png), [768](screenshots/portal-768.png), [1280](screenshots/portal-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (17): `a.btn.btn-primary "Open the Approvals queue" 210x37`, `button.btn.btn-secondary "Show" 50x24`, `a "Open" 33x16`, and 7 more
- C13 Tables (4): `table 1: no caption`, `table 1: 6 th without scope`, `table 1: 8 rows whose first cell is not a th`, and 1 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C15 Reflow (1): `21 px at 320`, `0 px at 200% zoom`

### `/portal/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 13 | 2 of 5 | 0 | 0 | 0.0943 (0.0943 to 0.0943) |
| 768 | 0 / 0 / 0 / 0 | 0 | 13 | 2 of 11 | 0 | 0 | 0.1735 (0.1735 to 0.2513) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 13 | 2 of 11 | 0 | 0 | 0.0588 (0.0588 to 0.1107) |

Screenshots: [375](screenshots/portal-admin-375.png), [768](screenshots/portal-admin-768.png), [1280](screenshots/portal-admin-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`
- C6 Denied routes (4): `coordinator: message without heading`, `patient: message without heading`, `pharmacist: message without heading`, and 1 more
- C7 Targets under 44 px (2): `a.btn.btn-secondary "Audit log" 94x39`, `a.btn.btn-primary "Oversight" 97x39`
- C13 Tables (8): `table 1: no caption`, `table 1: 6 th without scope`, `table 1: 2 rows whose first cell is not a th`, and 5 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/portal/care-team` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 20 | 8 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 26 | 8 | 0 | 0.1111 (0.1111 to 0.1111) |
| 1280 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 26 | 8 | 0 | 0.0045 (0.0045 to 0.0045) |

axe rules failed at 1280 px: `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/portal-care-team-375.png), [768](screenshots/portal-care-team-768.png), [1280](screenshots/portal-care-team-1280.png).

Rule checks with findings:

- C6 Denied routes (4): `admin: message without heading`, `coordinator: message without heading`, `patient: message without heading`, and 1 more
- C7 Targets under 44 px (17): `a.btn.btn-primary "Open the Approvals queue" 210x37`, `button.btn.btn-secondary "Show" 50x24`, `a "Open" 33x16`, and 7 more
- C13 Tables (4): `table 1: no caption`, `table 1: 6 th without scope`, `table 1: 8 rows whose first cell is not a th`, and 1 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C15 Reflow (1): `21 px at 320`, `0 px at 200% zoom`

### `/portal/coordinator` as coordinator

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 4 of 7 | 0 | 137 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 4 of 10 | 0 | 0 | 0.0745 (0.0745 to 0.0745) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 4 of 10 | 0 | 0 | 0.0056 (0.0056 to 0.0056) |

Wider than 375 px: `table "MRNNameContactUpcoming visitsPC-0000001A" (right edge 512px)`.

Screenshots: [375](screenshots/portal-coordinator-375.png), [768](screenshots/portal-coordinator-768.png), [1280](screenshots/portal-coordinator-1280.png).

Rule checks with findings:

- C6 Denied routes (4): `admin: message without heading`, `patient: message without heading`, `pharmacist: message without heading`, and 1 more
- C7 Targets under 44 px (4): `input "Visit date for PC-0000001" 136x38`, `button.btn.btn-secondary "Schedule" 72x24`, `input "Visit date for PC-0000002" 136x38`, and 1 more
- C8 Focus indicator (2): `input "Visit date for PC-0000001"`, `input "Visit date for PC-0000002"`
- C13 Tables (3): `table 1: no caption`, `table 1: 4 th without scope`, `table 1: 6 rows whose first cell is not a th`
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C15 Reflow (1): `192 px at 320`, `0 px at 200% zoom`

### `/portal/patient` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 1 / 1 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 1 / 1 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.0062 (0.0062 to 0.0062) |
| 1280 | 0 / 1 / 1 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.0038 (0.0038 to 0.0038) |

axe rules failed at 1280 px: `aria-prohibited-attr` (serious, 1 element), `landmark-unique` (moderate, 1 element).

Screenshots: [375](screenshots/portal-patient-375.png), [768](screenshots/portal-patient-768.png), [1280](screenshots/portal-patient-1280.png).

Rule checks with findings:

- C1 axe WCAG A and AA (1): `aria-prohibited-attr (serious, 1)`
- C6 Denied routes (4): `admin: message without heading`, `coordinator: message without heading`, `pharmacist: message without heading`, and 1 more
- C13 Tables (1): `table 1: 3 rows whose first cell is not a th`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/portal/pharmacy` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 13 | 2 of 12 | 0 | 50 | 0.0650 (0.0650 to 0.0650) |
| 768 | 0 / 0 / 0 / 0 | 0 | 13 | 1 of 15 | 0 | 0 | 0.1499 (0.1499 to 0.1499) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 13 | 9 of 15 | 0 | 0 | 0.0248 (0.0248 to 0.0248) |

Wider than 375 px: `section.ui-card "Medications and adherencePick a patient." (right edge 425px)`.

Screenshots: [375](screenshots/portal-pharmacy-375.png), [768](screenshots/portal-pharmacy-768.png), [1280](screenshots/portal-pharmacy-1280.png).

Rule checks with findings:

- C6 Denied routes (4): `admin: message without heading`, `coordinator: message without heading`, `patient: message without heading`, and 1 more
- C7 Targets under 44 px (2): `input#pharmacy-search "Search by name or MRN" 206x42`, `button.nav-link "PC-0000007 · Priya Hale" 206x37`
- C13 Tables (4): `table 1: no caption`, `table 1: 5 th without scope`, `table 1: 4 rows whose first cell is not a th`, and 1 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C15 Reflow (1): `105 px at 320`, `0 px at 200% zoom`

### `/prescriptions` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 2 / 0 | 0 | 12 | 1 of 5 | 0 | 61 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 2 / 0 | 0 | 12 | 1 of 8 | 0 | 0 | 0.1110 (0.1110 to 0.1110) |
| 1280 | 0 / 0 / 2 / 0 | 0 | 12 | 1 of 8 | 0 | 0 | 0.0040 (0.0040 to 0.0040) |

axe rules failed at 1280 px: `region` (moderate, 1 element), `skip-link` (moderate, 1 element).

Wider than 375 px: `form.card "Prescription image (PNG or JPEG, up to 5" (right edge 436px)`, `p "Synthetic prescriptions only. The dose l" (right edge 436px)`.

Screenshots: [375](screenshots/prescriptions-375.png), [768](screenshots/prescriptions-768.png), [1280](screenshots/prescriptions-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (1): `button.btn.btn-primary "Classify" 86x37`
- C12 Form error flow (4): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`, and 1 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`
- C15 Reflow (1): `116 px at 320`, `0 px at 200% zoom`

### `/reset-password` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/reset-password-375.png), [768](screenshots/reset-password-768.png), [1280](screenshots/reset-password-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (3): `input#reset-email 318x42`, `button.btn.btn-primary "Send reset link" 318x37`, `a "Back to sign in" 90x16`
- C12 Form error flow (3): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/reset-password/confirm` as anonymous

Opened as `/reset-password/confirm?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 0 | 0 | 0.0451 (0.0451 to 0.0451) |
| 768 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 0 | 0 | 0.0156 (0.0156 to 0.0156) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 13 | 3 of 3 | 0 | 0 | 0.0096 (0.0096 to 0.0096) |

Screenshots: [375](screenshots/reset-password-confirm-375.png), [768](screenshots/reset-password-confirm-768.png), [1280](screenshots/reset-password-confirm-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (3): `input#new-password 318x42`, `input#repeat-password 318x42`, `button.btn.btn-primary "Set new password" 318x37`
- C12 Form error flow (3): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/signup` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 3 of 3 | 1 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-375.png), [768](screenshots/signup-768.png), [1280](screenshots/signup-1280.png).

Rule checks with findings:

- C4 Disabled without reason (1): `button.btn.btn-primary "Send verification link"`
- C7 Targets under 44 px (3): `input#signup-email 286x42`, `button.btn.btn-primary "Send verification link" 286x37`, `a "Already have an account? Sign in" 204x16`
- C12 Form error flow (5): `submit disabled at rest`, `no error summary with links to the fields`, `no aria-invalid field`, and 2 more
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/signup/complete` as anonymous

Opened as `/signup/complete` with sessionStorage {"signup_token":"e2e-synthetic-token"}.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 8 of 10 | 1 | 0 | 0.5220 (0.5220 to 0.5220) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 8 of 10 | 1 | 0 | 0.2003 (0.2003 to 0.2003) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 8 of 10 | 1 | 0 | 0.1252 (0.1252 to 0.1252) |

Screenshots: [375](screenshots/signup-complete-375.png), [768](screenshots/signup-complete-768.png), [1280](screenshots/signup-complete-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (8): `input#signup-password 286x42`, `input#signup-confirm 286x42`, `input#signup-first_name 286x42`, and 5 more
- C12 Form error flow (3): `no error summary with links to the fields`, `no aria-invalid field`, `title does not start with "Error:"`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

### `/signup/verify` as anonymous

Opened as `/signup/verify?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 1 | 0 | 0.0169 (0.0169 to 0.0169) |
| 768 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 1 | 0 | 0.0042 (0.0042 to 0.0042) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 12 | 2 of 2 | 1 | 0 | 0.0026 (0.0026 to 0.0026) |

Screenshots: [375](screenshots/signup-verify-375.png), [768](screenshots/signup-verify-768.png), [1280](screenshots/signup-verify-1280.png).

Rule checks with findings:

- C7 Targets under 44 px (2): `button.btn.btn-primary "Verify" 286x37`, `a "Already have an account? Sign in" 204x16`
- C14 Headings, lang, title (1): `title "PredictiveCare"`

