# Admin pages after the redo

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
| `/admin` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.2162 |
| `/admin/invites` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.2162 |
| `/oversight` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.2162 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 0 | 14 | 0 | 0 | 0.1791 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 1 | 0 | 12 | 17 | 0 | 0.2333 |
| Totals (5 pages) | | 0 | 0 | 0 | 1 | 0 | 12 | 17 | 0 pages, max 0 | 0.2333 |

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
| `/admin` | admin | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/admin/invites` | admin | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/oversight` | admin | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/admin` | admin | 0 | 0 | 0 | 0 | 1 | 4 | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| `/portal/care-team` | physician | 0 | 0 | 0 | 0 | 0 | 4 | 17 | 0 | 0 | 0 | 0 | - | 4 | 0 | 1 | 0 | 0 | 0 |
| Total | | 0 | 0 | 0 | 0 | 4 | 8 | 17 | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 1 | 0 | 0 | 0 |
| Pages failing | | 0 | 0 | 0 | 0 | 4 | 2 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 0 | 0 |

### Denied routes (C6)

| Role | Route | Outcome | Lands on | Problems |
| --- | --- | --- | --- | --- |
| admin | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| anonymous | `/admin` | redirect | `/` | none |
| anonymous | `/admin/invites` | redirect | `/` | none |
| anonymous | `/oversight` | redirect | `/` | none |
| anonymous | `/portal/admin` | redirect | `/` | none |
| anonymous | `/portal/care-team` | redirect | `/` | none |
| coordinator | `/admin` | redirect | `/dashboard` | none |
| coordinator | `/admin/invites` | redirect | `/dashboard` | none |
| coordinator | `/oversight` | redirect | `/dashboard` | none |
| coordinator | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| coordinator | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| patient | `/admin` | redirect | `/dashboard` | none |
| patient | `/admin/invites` | redirect | `/dashboard` | none |
| patient | `/oversight` | redirect | `/dashboard` | none |
| patient | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| patient | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| pharmacist | `/admin` | redirect | `/dashboard` | none |
| pharmacist | `/admin/invites` | redirect | `/dashboard` | none |
| pharmacist | `/oversight` | redirect | `/dashboard` | none |
| pharmacist | `/portal/admin` | message without heading | `/portal/admin` | message without heading |
| pharmacist | `/portal/care-team` | message without heading | `/portal/care-team` | message without heading |
| physician | `/admin` | redirect | `/dashboard` | none |
| physician | `/admin/invites` | redirect | `/dashboard` | none |
| physician | `/oversight` | redirect | `/dashboard` | none |
| physician | `/portal/admin` | message without heading | `/portal/admin` | message without heading |

## Per page

### `/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 9 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.2162 (0.2162 to 0.2162) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 15 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

Screenshots: [375](screenshots/admin-375.png), [768](screenshots/admin-768.png), [1280](screenshots/admin-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`

### `/admin/invites` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 10 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.2162 (0.2162 to 0.2162) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 16 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

Screenshots: [375](screenshots/admin-invites-375.png), [768](screenshots/admin-invites-768.png), [1280](screenshots/admin-invites-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`

### `/oversight` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.2162 (0.2162 to 0.2162) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

Screenshots: [375](screenshots/oversight-375.png), [768](screenshots/oversight-768.png), [1280](screenshots/oversight-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`

### `/portal/admin` as admin

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 8 | 0 | 0 | 0.0083 (0.0083 to 0.0083) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.1791 (0.1791 to 0.1791) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 14 | 0 | 0 | 0.0035 (0.0035 to 0.0035) |

Screenshots: [375](screenshots/portal-admin-375.png), [768](screenshots/portal-admin-768.png), [1280](screenshots/portal-admin-1280.png).

Rule checks with findings:

- C5 Role indicator (1): `no "De-identified view" banner`
- C6 Denied routes (4): `coordinator: message without heading`, `patient: message without heading`, `pharmacist: message without heading`, and 1 more

### `/portal/care-team` as physician

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 22 | 8 | 0 | 0.2081 (0.2081 to 0.2081) |
| 768 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 28 | 8 | 0 | 0.2333 (0.2333 to 0.2333) |
| 1280 | 0 / 0 / 0 / 1 | 0 | 12 | 17 of 28 | 8 | 0 | 0.1101 (0.1101 to 0.1101) |

axe rules failed at 1280 px: `empty-table-header` (minor, 1 element).

Screenshots: [375](screenshots/portal-care-team-375.png), [768](screenshots/portal-care-team-768.png), [1280](screenshots/portal-care-team-1280.png).

Rule checks with findings:

- C6 Denied routes (4): `admin: message without heading`, `coordinator: message without heading`, `patient: message without heading`, and 1 more
- C7 Targets under 44 px (17): `a.btn.btn-primary "Open the Approvals queue" 210x37`, `button.btn.btn-secondary "Show" 50x24`, `a "Open" 33x16`, and 7 more
- C13 Tables (4): `table 1: no caption`, `table 1: 6 th without scope`, `table 1: 8 rows whose first cell is not a th`, and 1 more
- C15 Reflow (1): `21 px at 320`, `0 px at 200% zoom`

