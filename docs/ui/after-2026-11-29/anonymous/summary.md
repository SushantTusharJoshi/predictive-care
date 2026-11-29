# Anonymous pages after the redo

Generated 2026-11-29 by the Playwright audit in `frontend/e2e/`. Playwright 1.65.1, Chromium 159.0.8154.6 (headless, audio muted), axe-core 4.12.1, Next.js 15.5.19 production build (`next build` then `next start`).

Reproduce: `cd frontend && E2E_PORT=<free port> E2E_OUT=../docs/ui/after-2026-11-29/anonymous E2E_TITLE="Anonymous pages after the redo" npm run e2e:audit -- -g "as anonymous"`. This copy keeps only the seven pages of this group (the run also audits `/notifications/unsubscribe`, which belongs to another group) and only the 375 and 1280 px screenshots; the before numbers and screenshots are in [../../baseline-2026-11-29](../../baseline-2026-11-29/summary.md).

## How each number is measured

- Every API call is answered by Playwright route interception from a fixed synthetic fixture for the page's role (`frontend/e2e/fixtures/`). The signed-in state is the one `lib/api.ts` `login()` writes: `token`, `role`, `name` and `demo` in localStorage. A call with no fixture route, a redirect away from the page or an uncaught page error fails the run.
- Viewports: 375 x 812, 768 x 1024, 1280 x 800 CSS px, device scale 1, locale en-US, time zone UTC. Each page loads in a fresh browser context, waits for network idle plus 1.5 s, then is measured and given a full-page screenshot.
- axe: `axe.run` with default rules (WCAG 2.x A and AA plus best practices). Columns count affected elements by impact, at 1280 px.
- Contrast fails: text elements (and form fields) whose WCAG contrast ratio is below 4.5:1, or 3:1 for text of 24 px and up or 18.66 px bold and up. The background is the composite of ancestor background colors; text over a background image or gradient is skipped and counted as unknown in results.json. Disabled controls are exempt. Counted at 1280 px.
- Min font px: the smallest computed font size of any visible text, at any of the three widths (SVG chart labels included).
- Tap < 44 px: visible links, buttons, form fields and other focusable or clickable elements whose box is under 44 px wide or tall, at 375 px. Inline text links count too. The per-page tables also give the 24 px (WCAG 2.2 AA) count.
- Overflow px @375: how far the document is wider than the 375 px viewport (0 means no horizontal scroll).
- CLS: cumulative layout shift from a PerformanceObserver installed before load (largest session window, as Chrome reports it), measured to the end of the settle wait. API responses wait a fixed 300 ms so data lands after the first paint. Shift still depends on which frame each response lands in, so every page and width is loaded 3 times and the median is kept; the per-page tables give the range. The overview shows the largest median of the three widths. Between two runs of this harness some pages moved by up to about 0.2 (for example `/dashboard/patients` at 1280 px), so treat smaller CLS differences as noise.

Full per-page detail (failing contrast samples with colors, small tap targets, overflowing elements, axe rules) is in the run's `results.json`, not committed for this group.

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
| `/invite/accept` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/reset-password` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/reset-password/confirm` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup/complete` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `/signup/verify` | anonymous | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 0 | 0 | - | 0 | 0 | 0 | 0 | 0 | 0 |
| Total | | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Pages failing | | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

### Denied routes (C6)

| Role | Route | Outcome | Lands on | Problems |
| --- | --- | --- | --- | --- |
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

## Per page

### `/` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 17 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/root-375.png), [1280](screenshots/root-1280.png).

Rule checks: no findings.

### `/invite/accept` as anonymous

Opened as `/invite/accept?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0137 (0.0137 to 0.0137) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0042 (0.0042 to 0.0042) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0026 (0.0026 to 0.0026) |

Screenshots: [375](screenshots/invite-accept-375.png), [1280](screenshots/invite-accept-1280.png).

Rule checks: no findings.


### `/reset-password` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 16 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/reset-password-375.png), [1280](screenshots/reset-password-1280.png).

Rule checks: no findings.

### `/reset-password/confirm` as anonymous

Opened as `/reset-password/confirm?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0096 (0.0096 to 0.0096) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0044 (0.0044 to 0.0044) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 5 | 0 | 0 | 0.0027 (0.0027 to 0.0027) |

Screenshots: [375](screenshots/reset-password-confirm-375.png), [1280](screenshots/reset-password-confirm-1280.png).

Rule checks: no findings.

### `/signup` as anonymous

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 4 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-375.png), [1280](screenshots/signup-1280.png).

Rule checks: no findings.

### `/signup/complete` as anonymous

Opened as `/signup/complete` with sessionStorage {"signup_token":"e2e-synthetic-token"}.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 13 | 0 | 0 | 0.0000 (0.0000 to 0.0000) |

Screenshots: [375](screenshots/signup-complete-375.png), [1280](screenshots/signup-complete-1280.png).

Rule checks: no findings.

### `/signup/verify` as anonymous

Opened as `/signup/verify?token=e2e-synthetic-token`.

| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 375 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0017 (0.0017 to 0.0017) |
| 768 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0007 (0.0007 to 0.0007) |
| 1280 | 0 / 0 / 0 / 0 | 0 | 14 | 0 of 3 | 0 | 0 | 0.0004 (0.0004 to 0.0004) |

Screenshots: [375](screenshots/signup-verify-375.png), [1280](screenshots/signup-verify-1280.png).

Rule checks: no findings.

