# UI audit after the redo (combined)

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
| `/` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/admin` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/admin/invites` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/alerts` (empty: the list route gives physicians no risk) | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/approvals` | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0305 |
| `/dashboard` | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0083 |
| `/dashboard/patients` | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0083 |
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0137 |
| `/notifications` | patient | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0151 |
| `/notifications/unsubscribe` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 1 | 0 | 0.0058 |
| `/oversight` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/patient/pt-0001` | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0083 |
| `/portal` (redirects to the role home) | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0067 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0083 |
| `/portal/coordinator` | coordinator | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0098 |
| `/portal/patient` | patient | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0072 |
| `/portal/pharmacy` | pharmacist | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0234 |
| `/prescriptions` | pharmacist | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0075 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | 0 | 16 | 0 | 0 | 0.0000 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0096 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0000 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.0017 |
| Totals (24 pages) | | 0 | 0 | 0 | 0 | 0 | 14 | 1 | 0 pages, max 0 | 0.0305 |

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
| `/` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/admin` | admin | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/admin/invites` | admin | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/alerts` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/approvals` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/dashboard` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/dashboard/patients` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/notifications` | patient | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/notifications/unsubscribe` | anonymous | 0 | 0 | 0 | 0 | - | - | 1 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/oversight` | admin | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/patient/pt-0001` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal` | physician | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/coordinator` | coordinator | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/patient` | patient | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/pharmacy` | pharmacist | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/prescriptions` | pharmacist | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| Total | | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Pages failing | | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Denied routes (C6)

| Role | Route | Outcome | Lands on | Problems |
| --- | --- | --- | --- | --- |
| admin | `/alerts` | denied heading | `/alerts` | none |
| admin | `/approvals` | denied heading | `/approvals` | none |
| admin | `/notifications` | denied heading | `/notifications` | none |
| admin | `/portal/care-team` | denied heading | `/portal/care-team` | none |
| admin | `/portal/coordinator` | denied heading | `/portal/coordinator` | none |
| admin | `/portal/patient` | denied heading | `/portal/patient` | none |
| admin | `/portal/pharmacy` | denied heading | `/portal/pharmacy` | none |
| admin | `/prescriptions` | denied heading | `/prescriptions` | none |
| anonymous | `/admin` | redirect | `/` | none |
| anonymous | `/admin/invites` | redirect | `/` | none |
| anonymous | `/alerts` | redirect | `/` | none |
| anonymous | `/approvals` | redirect | `/` | none |
| anonymous | `/dashboard` | redirect | `/` | none |
| anonymous | `/dashboard/patients` | redirect | `/` | none |
| anonymous | `/notifications` | redirect | `/` | none |
| anonymous | `/oversight` | redirect | `/` | none |
| anonymous | `/patient/pt-0001` | redirect | `/` | none |
| anonymous | `/portal/admin` | redirect | `/` | none |
| anonymous | `/portal/care-team` | redirect | `/` | none |
| anonymous | `/portal/coordinator` | redirect | `/` | none |
| anonymous | `/portal/patient` | redirect | `/` | none |
| anonymous | `/portal/pharmacy` | redirect | `/` | none |
| anonymous | `/prescriptions` | redirect | `/` | none |
| coordinator | `/admin` | denied heading | `/admin` | none |
| coordinator | `/admin/invites` | denied heading | `/admin/invites` | none |
| coordinator | `/alerts` | denied heading | `/alerts` | none |
| coordinator | `/dashboard/patients` | denied heading | `/dashboard/patients` | none |
| coordinator | `/notifications` | denied heading | `/notifications` | none |
| coordinator | `/oversight` | denied heading | `/oversight` | none |
| coordinator | `/portal/admin` | denied heading | `/portal/admin` | none |
| coordinator | `/portal/care-team` | denied heading | `/portal/care-team` | none |
| coordinator | `/portal/patient` | denied heading | `/portal/patient` | none |
| coordinator | `/portal/pharmacy` | denied heading | `/portal/pharmacy` | none |
| coordinator | `/prescriptions` | denied heading | `/prescriptions` | none |
| patient | `/admin` | denied heading | `/admin` | none |
| patient | `/admin/invites` | denied heading | `/admin/invites` | none |
| patient | `/alerts` | denied heading | `/alerts` | none |
| patient | `/approvals` | denied heading | `/approvals` | none |
| patient | `/dashboard` | denied heading | `/dashboard` | none |
| patient | `/dashboard/patients` | denied heading | `/dashboard/patients` | none |
| patient | `/oversight` | denied heading | `/oversight` | none |
| patient | `/patient/pt-0001` | denied heading | `/patient/pt-0001` | none |
| patient | `/portal/admin` | denied heading | `/portal/admin` | none |
| patient | `/portal/care-team` | denied heading | `/portal/care-team` | none |
| patient | `/portal/coordinator` | denied heading | `/portal/coordinator` | none |
| patient | `/portal/pharmacy` | denied heading | `/portal/pharmacy` | none |
| patient | `/prescriptions` | denied heading | `/prescriptions` | none |
| pharmacist | `/admin` | denied heading | `/admin` | none |
| pharmacist | `/admin/invites` | denied heading | `/admin/invites` | none |
| pharmacist | `/alerts` | denied heading | `/alerts` | none |
| pharmacist | `/approvals` | denied heading | `/approvals` | none |
| pharmacist | `/dashboard/patients` | denied heading | `/dashboard/patients` | none |
| pharmacist | `/notifications` | denied heading | `/notifications` | none |
| pharmacist | `/oversight` | denied heading | `/oversight` | none |
| pharmacist | `/portal/admin` | denied heading | `/portal/admin` | none |
| pharmacist | `/portal/care-team` | denied heading | `/portal/care-team` | none |
| pharmacist | `/portal/coordinator` | denied heading | `/portal/coordinator` | none |
| pharmacist | `/portal/patient` | denied heading | `/portal/patient` | none |
| physician | `/admin` | denied heading | `/admin` | none |
| physician | `/admin/invites` | denied heading | `/admin/invites` | none |
| physician | `/notifications` | denied heading | `/notifications` | none |
| physician | `/oversight` | denied heading | `/oversight` | none |
| physician | `/portal/admin` | denied heading | `/portal/admin` | none |
| physician | `/portal/coordinator` | denied heading | `/portal/coordinator` | none |
| physician | `/portal/patient` | denied heading | `/portal/patient` | none |
| physician | `/portal/pharmacy` | denied heading | `/portal/pharmacy` | none |

## Per page

### `/` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/root-375.png), [768](screenshots/root-768.png), [1280](screenshots/root-1280.png).

Rule checks: no findings.

### `/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/admin-375.png), [768](screenshots/admin-768.png), [1280](screenshots/admin-1280.png).

Rule checks: no findings.

### `/admin/invites` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 10 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 10 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/admin-invites-375.png), [768](screenshots/admin-invites-768.png), [1280](screenshots/admin-invites-1280.png).

Rule checks: no findings.

### `/alerts` as physician

Opened as `/alerts`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 11 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/alerts-375.png), [768](screenshots/alerts-768.png), [1280](screenshots/alerts-1280.png).

Rule checks: no findings.

### `/approvals` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 22 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 22 | 0 | 0 | 0.0087 (0.0087 to 0.0087) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 28 | 0 | 0 | 0.0305 (0.0305 to 0.0305) |

Screenshots: [375](screenshots/approvals-375.png), [768](screenshots/approvals-768.png), [1280](screenshots/approvals-1280.png).

Rule checks: no findings.

### `/dashboard` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 11 | 0 | 0 | 0.0083 (0.0083 to 0.0083) |

Screenshots: [375](screenshots/dashboard-375.png), [768](screenshots/dashboard-768.png), [1280](screenshots/dashboard-1280.png).

Rule checks: no findings.

### `/dashboard/patients` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 22 | 0 | 0 | 0.0083 (0.0083 to 0.0083) |

Screenshots: [375](screenshots/dashboard-patients-375.png), [768](screenshots/dashboard-patients-768.png), [1280](screenshots/dashboard-patients-1280.png).

Rule checks: no findings.

### `/invite/accept` as anonymous

Opened as `/invite/accept?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0137 (0.0137 to 0.0137) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0042 (0.0000 to 0.0042) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0026 (0.0026 to 0.0026) |

Screenshots: [375](screenshots/invite-accept-375.png), [768](screenshots/invite-accept-768.png), [1280](screenshots/invite-accept-1280.png).

Rule checks: no findings.

### `/notifications` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0151 (0.0151 to 0.0151) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0029 (0.0029 to 0.0029) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 7 | 0 | 0 | 0.0090 (0.0090 to 0.0090) |

Screenshots: [375](screenshots/notifications-375.png), [768](screenshots/notifications-768.png), [1280](screenshots/notifications-1280.png).

Rule checks: no findings.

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

### `/oversight` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/oversight-375.png), [768](screenshots/oversight-768.png), [1280](screenshots/oversight-1280.png).

Rule checks: no findings.

### `/patient/pt-0001` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0044 (0.0044 to 0.0044) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 22 | 0 | 0 | 0.0083 (0.0083 to 0.0083) |

Screenshots: [375](screenshots/patient-pt-0001-375.png), [768](screenshots/patient-pt-0001-768.png), [1280](screenshots/patient-pt-0001-1280.png).

Rule checks: no findings.

### `/portal` as physician

Opened as `/portal`; it lands on `/portal/care-team`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 24 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 24 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 30 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/portal-375.png), [768](screenshots/portal-768.png), [1280](screenshots/portal-1280.png).

Rule checks: no findings.

### `/portal/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0039 (0.0039 to 0.0039) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0067 (0.0067 to 0.0067) |

Screenshots: [375](screenshots/portal-admin-375.png), [768](screenshots/portal-admin-768.png), [1280](screenshots/portal-admin-1280.png).

Rule checks: no findings.

### `/portal/care-team` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 24 | 0 | 0 | 0.0000 (0.0000 to 0.0840) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 24 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 30 | 0 | 0 | 0.0083 (0.0083 to 0.0773) |

Screenshots: [375](screenshots/portal-care-team-375.png), [768](screenshots/portal-care-team-768.png), [1280](screenshots/portal-care-team-1280.png).

Rule checks: no findings.

### `/portal/coordinator` as coordinator

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 12 | 0 | 0 | 0.0098 (0.0098 to 0.0098) |

Screenshots: [375](screenshots/portal-coordinator-375.png), [768](screenshots/portal-coordinator-768.png), [1280](screenshots/portal-coordinator-1280.png).

Rule checks: no findings.

### `/portal/patient` as patient

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.0072 (0.0072 to 0.0072) |

Screenshots: [375](screenshots/portal-patient-375.png), [768](screenshots/portal-patient-768.png), [1280](screenshots/portal-patient-1280.png).

Rule checks: no findings.

### `/portal/pharmacy` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0234 (0.0234 to 0.0234) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0075 (0.0075 to 0.0075) |

Screenshots: [375](screenshots/portal-pharmacy-375.png), [768](screenshots/portal-pharmacy-768.png), [1280](screenshots/portal-pharmacy-1280.png).

Rule checks: no findings.

### `/prescriptions` as pharmacist

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0075 (0.0075 to 0.0075) |

Screenshots: [375](screenshots/prescriptions-375.png), [768](screenshots/prescriptions-768.png), [1280](screenshots/prescriptions-1280.png).

Rule checks: no findings.

### `/reset-password` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/reset-password-375.png), [768](screenshots/reset-password-768.png), [1280](screenshots/reset-password-1280.png).

Rule checks: no findings.

### `/reset-password/confirm` as anonymous

Opened as `/reset-password/confirm?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0096 (0.0096 to 0.0096) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0044 (0.0044 to 0.0044) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0027 (0.0027 to 0.0027) |

Screenshots: [375](screenshots/reset-password-confirm-375.png), [768](screenshots/reset-password-confirm-768.png), [1280](screenshots/reset-password-confirm-1280.png).

Rule checks: no findings.

### `/signup` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-375.png), [768](screenshots/signup-768.png), [1280](screenshots/signup-1280.png).

Rule checks: no findings.

### `/signup/complete` as anonymous

Opened as `/signup/complete` with sessionStorage {"signup_token":"e2e-synthetic-token"}.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-complete-375.png), [768](screenshots/signup-complete-768.png), [1280](screenshots/signup-complete-1280.png).

Rule checks: no findings.

### `/signup/verify` as anonymous

Opened as `/signup/verify?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0017 (0.0017 to 0.0017) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0007 (0.0007 to 0.0007) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0004 (0.0004 to 0.0004) |

Screenshots: [375](screenshots/signup-verify-375.png), [768](screenshots/signup-verify-768.png), [1280](screenshots/signup-verify-1280.png).

Rule checks: no findings.


## Known items after the combined run (2026-11-29)

- `/notifications/unsubscribe`: the one C7 finding (the Unsubscribe button was 37 px tall) is fixed in the same PR as this report; it now uses the shared Button.
- Intermittent React hydration error #418: seen once on `/invite/accept` at 768 px in this run and in 1 of 15 repeats of that page (agent runs also saw it once on `/alerts`). Not reproduced on demand; to investigate with a development build, which prints the mismatching node.
- All 66 denied-route visits (C6) passed. Every other page and check: 0 findings.
