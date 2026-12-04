# Design system

The shared look and behaviour of the PredictiveCare frontend: design tokens, the components in
`frontend/components/ui/`, and the rules every screen follows. Audience: anyone building or redoing a page.
Patients may be elderly or stressed, so the rules lean towards large text, calm layouts and plain words.

Files:

| What | Where |
| --- | --- |
| Tokens, base styles, reduced-motion rules, legacy class bridge | `frontend/app/globals.css` |
| Component styles (`ui-` classes) | `frontend/components/ui/ui.css` |
| Components (import from `components/ui`) | `frontend/components/ui/*.tsx`, barrel `index.ts` |
| Icons (inline SVG set) | `frontend/components/ui/icons.tsx` |
| Motion hooks and chart colours | `frontend/components/ui/motion.ts` |
| Layout primitives | `frontend/components/ui/Layout.tsx` |
| Reference page (copy its structure) | `frontend/components/ui/examples/ExamplePage.tsx` |
| Theme cookie and the pre-paint script | `frontend/lib/theme.ts` |
| UI rules (41) and the audit checks C1 to C18 | [`docs/ui/rules.md`](rules.md) |
| Contrast check | `frontend/scripts/check-contrast.mjs` |
| Tests | `frontend/__tests__/ui/` |

## Tokens

All tokens are CSS custom properties on `:root`. Use them through the components or in a `ui-` class; do not
write hex values, pixel font sizes or millisecond durations in a page.

### Colour roles

Light is the default theme. The dark theme overrides the same names under `:root[data-theme='dark']`.

| Token | Use it for | Light | Dark |
| --- | --- | --- | --- |
| `--color-bg` | page background | #f5f7fa | #0b1220 |
| `--color-surface` | cards, dialogs, inputs | #ffffff | #121b2d |
| `--color-surface-sunken` | zebra rows, table header, empty states | #eef2f6 | #1a2438 |
| `--color-border` | dividers and card edges (decorative) | #d9e0e8 | #2a364d |
| `--color-border-strong` | input and secondary button borders (3:1) | #737f92 | #6f7f99 |
| `--color-text` | body text, headings | #0f172a | #f1f5f9 |
| `--color-text-secondary` | supporting text, labels | #334155 | #cbd5e1 |
| `--color-text-muted` | captions, axis labels, metadata | #4a5568 | #a3b1c5 |
| `--color-accent` | links and accent text or icons | #1d4ed8 | #7fb2fb |
| `--color-accent-solid` / `-hover` | primary button fill | #2563eb / #1d4ed8 | #2d6bee / #2563eb |
| `--color-on-accent` | text on the accent fill | #ffffff | #ffffff |
| `--color-accent-subtle` | current nav item, row highlight | #e7efff | #1a2d50 |
| `--color-success`, `-warning`, `-danger`, `-info` | status text and icons on neutral surfaces | see globals.css | see globals.css |
| `--color-<status>-subtle` | status tint (badge, alert background) | | |
| `--color-<status>-on-subtle` | text on that tint | | |
| `--color-danger-solid` / `-hover`, `--color-on-danger` | danger button | | |
| `--color-focus` | focus ring | #1d4ed8 | #7fb2fb |
| `--color-chart-1` to `-4`, `--color-chart-grid` | chart series and grid lines | | |

Which colour may sit on which background is fixed by the pairs in `scripts/check-contrast.mjs`:

- any text token (`text`, `text-secondary`, `text-muted`, `accent`, the four status colours) on `bg`, `surface`
  or `surface-sunken`;
- `text`, `text-secondary`, `text-muted` and `accent` on `accent-subtle`;
- `<status>-on-subtle` and `text` on `<status>-subtle`;
- `on-accent` on `accent-solid` and its hover, `on-danger` on `danger-solid` and its hover;
- `border-strong`, `focus`, `accent-solid` and the chart series on the three neutral backgrounds (3:1).

Any other combination is unchecked: add the pair to the script before using it.

### Type

Inter (already loaded by `next/font` in `app/layout.tsx`, self-hosted at build time), 16 px root.

| Token | Size | Use |
| --- | --- | --- |
| `--font-size-sm` | 14 px | secondary text only: captions, hints, table headers, badges |
| `--font-size-base` | 16 px | body, inputs, buttons |
| `--font-size-md` | 18 px | card subtitles, key values |
| `--font-size-lg` | 20 px | card and section titles |
| `--font-size-xl` | 24 px | page title on phones |
| `--font-size-2xl` | 30 px | page title from 768 px, brand |

Line heights `--line-height-tight` (1.25, headings) and `--line-height-base` (1.5, text). Weights
`--font-weight-regular`, `-medium`, `-semibold`, `-bold`.

### Spacing, radii, shadows, layers

- Spacing on a 4/8 px grid: `--space-1` 4, `-2` 8, `-3` 12, `-4` 16, `-5` 20, `-6` 24, `-8` 32, `-10` 40,
  `-12` 48, `-16` 64 (px).
- Radii: `--radius-sm` 6, `-md` 8, `-lg` 12, `-xl` 16, `-full` (pill).
- Shadows: `--shadow-sm` (cards), `-md`, `-lg` (dialogs, toasts); each theme has its own values.
- Layers: `--z-sticky` 10, `--z-nav` 50, `--z-dropdown` 100, `--z-overlay` 200, `--z-modal` 210,
  `--z-toast` 300, `--z-skip-link` 400.
- Layout: `--tap-target` 44 px, `--container-max` 1200 px, `--container-narrow` 720 px, `--container-gutter`
  16 px, 24 px from 768 px, 32 px from 1280 px. Breakpoints used: 480, 640, 768, 1024 (nav), 1280 px.

### Motion

| Token | Value | Use |
| --- | --- | --- |
| `--duration-fast` | 150 ms | hover and press feedback |
| `--duration-base` | 200 ms | backdrop fade, menu open, tab underline |
| `--duration-slow` | 250 ms | dialog, toast and tab panel entrance, chart draw-in |
| `--duration-shimmer` | 1600 ms | skeleton light sweep (a loop, not movement) |
| `--duration-highlight` | 2400 ms | one fade of a newly arrived row (not movement) |
| `--ease-standard`, `--ease-out`, `--ease-in` | | general, entrances, exits |

## Components

Import from `components/ui`, for example `import { Button, Card } from '../components/ui'`.

| Component | Purpose and main props |
| --- | --- |
| `PageContainer` | The page's `<main id="main">`, centred with responsive gutters. `width="narrow"` for forms. |
| `PageHeader` | The one `h1` of a page. `title`, `description`, `actions`. |
| `Card` | A surface. With `title` it is a `<section>` named by an `h2` (`titleAs="h3"` when nested). `description`, `actions`, `padding="lg"`. |
| `DataTable` | Records. `caption` (required, `captionHidden` to hide it visually), `columns` (`key`, `header`, `render`, `numeric`, `rowHeader` for the cell that names the row), `rows`, `rowKey`, `emptyTitle`, `isNew` (one-time highlight), `rowData` (data attributes on a row's `tr`; `data-flagged="true"` draws a warning bar on its first cell). Sticky header inside a `maxHeight` box (default `min(70vh, 640px)`, `null` to let it grow), zebra rows, right-aligned tabular numbers, sideways scroll on phones. |
| `Badge` | Short status or category. `tone` neutral, info, success, warning, danger; each status tone adds its own icon. |
| `RiskBadge` | `level` low, moderate or high reads "Low risk", "Moderate risk", "High risk" with a distinct icon and colour; anything else reads "Not enough data yet". `value` adds a figure. |
| `Button` | `variant` primary, secondary (default), danger, ghost; `icon`; `loading` with `loadingText`; `fullWidth`. Defaults to `type="button"`. |
| `ButtonLink` | A `next/link` drawn as a button, for actions that go to another page. `href`, `variant` (not danger), `icon`, `fullWidth`. Replaces `<a className="btn ...">`. |
| `Field` | Wraps one control with a visible label, `hint`, `error` and `optional` marker, and wires `id`, `aria-describedby` and `aria-invalid`. |
| `Input`, `Select` | Styled native input and select, 44 px tall, 16 px text. `Input type="file"` styles the picker button too. |
| `Textarea` | Multi-line text inside a `Field`, three lines by default, resizes vertically. |
| `Checkbox` | A checkbox with its own `label` and optional `hint`; not inside `Field`. The input is a 44 px target and the label toggles it too. |
| `Fieldset` | Groups related controls (several checkboxes) under a visible `legend`, optional `hint`. |
| `DateInput` | A memorable date (date of birth) as day, month and year boxes under one legend, never a picker. `id` (the day box is `${id}-day`), `legend`, `hint`, `error`, `optional`, `value`/`onChange` as `DateParts`, `autoCompletePrefix="bday"`. `datePartsToIso` gives `YYYY-MM-DD`, `''` when empty, `null` when partly filled. |
| `ErrorSummary` | The top of a form after a failed submit: "There is a problem" and one item per `FormError` (`field` is the control's id, linked; leave it out for a problem no field can fix). Takes focus when shown and when `focusKey` changes, and starts the page title with "Error: " while shown. Pair it with `Field` `error` (use `errorFor`), `noValidate` on the form and a submit button that is never disabled at rest. |
| `Stack`, `Cluster`, `Grid` | Layout without inline styles. `gap` is a spacing step (1 to 12). `Stack` is a column, `Cluster` a wrapping row (`justify` start, between, end), `Grid` equal columns at `min` sm 160, md 240 or lg 320 px, one column on phones. `as` ul or ol for lists. |
| `FilterBar` | Filters above a list: labelled `Field`s and `Checkbox`es side by side, bottom-aligned, one per row on phones. `label` names the group. |
| `StatGroup`, `Stat` | Key figures as a definition list. `Stat`: `label`, `value` (shows "-" when null), `detail`, `status` (a `Badge` or `RiskBadge`; never colour the value). |
| `Tabs` | `label`, `items` (`id`, `label`, `content`), controlled (`value`, `onChange`) or not (`defaultValue`). Arrow keys, Home, End. |
| `Dialog` | Modal with `title`, `description`, `footer`, `initialFocus`. Traps focus, Escape closes, returns focus, locks page scroll. |
| `ConfirmDialog` | For destructive actions: `title`, `message`, `confirmLabel` (name the action), `onConfirm`, `onCancel`, `loading`. Opens on Cancel; the backdrop does not close it. |
| `ToastProvider`, `useToast` | `show({ tone, title, description, duration })`. In `app/layout.tsx` already. |
| `Skeleton` | Placeholder shapes sized like the content; `label` announces loading once. |
| `EmptyState` | Nothing yet: `title`, `description`, `action`, `icon`. |
| `Alert` | A message in the page: `tone`, `title`, children, `action`. Danger is `role="alert"`, others `role="status"`, `role={null}` for a static note. |
| `ThemeToggle` | Light or dark switch (`aria-pressed`). In the nav and on the sign-in page. |
| `Icon` | `name` from the set in `icons.tsx`, `size`, `label` only when the icon stands alone. |
| `useChartDrawIn`, `CHART` | Spread `useChartDrawIn()` on a recharts series for a one-time draw-in; `CHART` gives theme-aware colours, ticks and tooltip styles. |
| `useNewKeys` | `useNewKeys(keys or null while loading, reset)` returns the keys that arrived since the last list, for `DataTable` `isNew` or the `ui-arrive` class. Nothing is new on the first load or right after `reset` (for example the filters as a string) changes. |
| `useReducedMotion` | True for reduced-motion viewers, for any motion driven from JavaScript. |

The app shell is `components/Nav.tsx` (skip link, sticky header, links from `GET /auth/me`, account, theme
toggle, and a Menu button under 1024 px) plus `PageContainer`. `components/portal/PortalPage.tsx` puts both
around every role home.

- Role indicator: the header shows who is signed in and the role (`data-testid="role-indicator"`) at every width,
  outside the folding phone menu. Until `GET /auth/me` answers it shows the name and role sign-in stored, so the
  header does not jump.
- De-identified banner: for a role whose `visibility.deidentified` is true (the admin) the header carries a
  persistent "De-identified view" note on every page (`data-testid="deidentified-banner"`).
- Denied state: `components/RoleDenied.tsx`. `DeniedState` (inside a page) and `DeniedPage` (a whole page with
  the nav) are what a signed-in role sees when it opens a page it cannot use: the h1 "Not available for your
  role", the sentence "This page is not available for your role.", the role's own pages (from the nav items,
  without the refused one), an optional `alternative` link, and "Go to your home page". Never a blank page, a 404
  or a silent redirect. Pages keep their own role check and render `<DeniedPage />` when it fails, before
  fetching anything; `PortalPage` does this for the role homes.
- `RoleGate` (same file) wraps a page with no role check of its own; who may open it is `ROUTE_ACCESS` in
  `lib/roles.ts` (`/dashboard`, `/dashboard/patients`, `/patient/[id]`; the admin may open the patient
  list and record, which the server de-identifies). The page mounts, and so fetches, only after `GET /auth/me` shows
  the role may use it.
- Titles: every route has its own title, "<screen> | PredictiveCare", from the `metadata` of its own `layout.tsx`
  (the pages are client components, which cannot export metadata). Titles name the screen, never a patient
  (`/patient/[id]` is "Patient record" for everyone).
- Idle timeout (`components/IdleWarning.tsx`, `lib/idle.ts`, rendered by the nav on signed-in pages): after 30
  minutes with no keyboard, pointer, touch or scroll input in any tab (the last activity time is shared through
  `localStorage`), the session ends the way a 401 does. 2 minutes before, an "Are you still there?" dialog counts
  down with "Stay signed in" and "Sign out now"; once it is up, only "Stay signed in" resets the clock. The timer is
  in the browser only: the server does not end an idle session (its `SESSION_TIMEOUT_MINUTES` setting is read by no
  code), and the JWT itself expires after `JWT_EXPIRE_HOURS`.
- Disable two-factor form on `/account/two-factor`: a wrong password is shown under the password field, a wrong code
  under the code field.
- A 401 from `api()` (`lib/api.ts`) means the session ended: it clears the stored session and goes back to sign-in.
  Two calls are the exception (`ANSWERED_401`): `/auth/login` (wrong password) and `/auth/mfa/verify` (wrong code),
  where the 401 is the answer, so the page shows the message and keeps what was typed. The enrol and disable checks on
  `/account/two-factor` answer a wrong password or code with 400, which never signs out.

Layout helpers in `ui.css` (the `Stack`, `Cluster` and `Grid` components use the first three): `ui-stack`
(vertical gap), `ui-cluster` (wrapping row), `ui-grid` (equal columns), `ui-dl` (label over value grid),
`ui-list` (rows with dividers), `ui-text-secondary`, `ui-text-muted`, `ui-text-sm`, `ui-tabular`,
`ui-capitalize`. Motion classes: `ui-anim-enter` (a short fade and rise for content that appears after an action,
such as an inline form), `ui-arrive` (the one-time highlight of a new item). Both stop for reduced motion.

Icons in the set: check-circle, alert-triangle, alert-octagon, info, help-circle, x, menu, sun, moon,
chevron-down, spinner, inbox, log-out, search, calendar, clock, plus, check, arrow-left, chevron-right,
external-link, download, upload, trash, edit, filter, refresh, user, users, mail, bell, flag, file, pill, shield,
activity, eye.

### Reference page

`components/ui/examples/ExamplePage.tsx` is a complete page built only from these components: `Nav`, then
`PageContainer` with one `PageHeader` (with a `ButtonLink` action), a `StatGroup`, and a `Card` holding a
`FilterBar` and a `DataTable` with `RiskBadge` and `Badge` cells. It shows every state: loading (`Skeleton`
shaped like the content), failed (`Alert`), no matches (the table's empty state), and a destructive action behind
`ConfirmDialog` with a toast when done. It is not a route. `__tests__/ui/foundation.test.tsx` renders it with
axe and walks each state. Copy its structure, not its data.

## Usage rules

1. One `PageHeader` (one `h1`) per page; cards below use `h2`, nested cards `h3`.
2. One primary button per view. Destructive actions use the danger variant behind a `ConfirmDialog` whose
   button names the action.
3. Status and risk always show words and an icon as well as colour: use `Badge`, `RiskBadge` or `Alert`, never a
   coloured dot or coloured text alone. A missing or unknown risk reads "Not enough data yet".
4. Tables of records use `DataTable` with a caption. Numbers are `numeric`. A table with no rows shows its empty
   state, never an empty grid.
5. Loading shows `Skeleton` shapes the size of the coming content, so nothing jumps when data arrives.
6. Toasts confirm what the viewer just did. Errors that need action go in an `Alert` on the page as well.
7. Keep the patient screens calm: one column on phones, generous spacing, plain sentences, no jargon in labels.
8. New colours, sizes or durations become tokens first; then add any new colour pair to the contrast script.
9. New icons go into `icons.tsx` in the same style (24 px grid, 2 px round strokes, `currentColor`).

## Accessibility rules

- Text: body at least 16 px, secondary text at least 14 px, nothing smaller.
- Contrast: WCAG AA, 4.5:1 for text and 3:1 for UI parts and chart marks, in both themes. Checked by
  `node frontend/scripts/check-contrast.mjs` and by the test suite.
- Tap targets at least 44 by 44 px (buttons, inputs, nav links, icon buttons).
- Every control has a visible label (`Field`); placeholders are not labels.
- Keyboard: every action works from the keyboard; the focus ring (`--color-focus`, 3 px) is always visible on
  keyboard focus; dialogs trap focus and return it; tabs follow the WAI-ARIA tabs pattern.
- Landmarks: skip link to `<main>`, one `<nav aria-label="Main">`, one `<main>` per page.
- Live updates: a status line that appears after an action uses `role="status"`; errors use `role="alert"`.
- Motion: nothing flashes; loops are slow sweeps; no layout shift from motion (only opacity, transform and
  colour animate). With `prefers-reduced-motion: reduce` every duration token is 0, every animation and
  transition finishes at once, loops stop, and charts do not draw in.
- Responsive: checked at 375, 768 and 1280 px with no sideways page scroll; wide tables scroll inside their own
  focusable box.

## Theme

Light by default. A viewer who has not chosen follows `prefers-color-scheme`, live. The toggle stores the
choice in the `pc-theme` cookie (only `light` or `dark`), not localStorage, because sign-out clears
localStorage. The inline script from `lib/theme.ts` sets `data-theme` on `<html>` before first paint, so there
is no flash of the wrong theme.

## Migration status

Moved to the new components: the shell (`app/layout.tsx`, `components/Nav.tsx`,
`components/portal/PortalPage.tsx` including its `Section` and `Notice` helpers), the sign-in page
(`app/page.tsx`), the patient portal home (`components/portal/PatientHome.tsx`, route `/portal/patient`), the
pharmacist home (`components/portal/PharmacyHome.tsx`, route `/portal/pharmacy`) and the care coordinator home
(`components/portal/CoordinatorHome.tsx`, route `/portal/coordinator`). The clinician pages
are moved too: `/portal` (redirect), `/portal/care-team` (`components/portal/CareTeamHome.tsx`), `/dashboard`,
`/dashboard/patients` and `/patient/[id]`, with their shared pieces in `components/clinical/` (`IdentityStrip`,
the patient record sections, display helpers and `clinical.css`). So are the admin pages `/admin`,
`/admin/invites`, `/oversight` and `/portal/admin` (`components/portal/AdminHome.tsx`), which share
`components/admin/Deidentified.tsx` (the "Hidden" token for a name, date of birth or contact detail).
The work queues `/approvals` and `/alerts` and the prescription check `/prescriptions` (`RxClassify.tsx`) are moved
as well. The patient's email reminders page `/notifications` is moved too; the patient pages share `.ui-patient` in `ui.css`
(48 px targets and 16 px reading text for every control inside), and the patient home reads its doses, visits and
adherence in plain words (for example "500 mg, twice a day", "Reminder at 8:00 AM", "Saturday, December 5, 2026").

The pages used before sign-in share `components/AuthShell.tsx` and the form error flow (`ErrorSummary`, `Field`,
`DateInput`): `/` (sign in and demo logins), `/signup`, `/signup/verify`, `/signup/complete`, `/reset-password`,
`/reset-password/confirm` and `/invite/accept`.

Still on inline styles, to be redone:

| Route | File |
| --- | --- |
| `/notifications/unsubscribe` | `app/notifications/unsubscribe/page.tsx`, `UnsubscribeForm.tsx` |

Until they are redone, those screens read correctly in both themes through the legacy bridge at the end of
`globals.css`: the old variable names (`--bg`, `--tx3`, `--red` and the rest) point at the new roles, and the
old classes (`card`, `btn`, `badge-*`, `nav-link`, bare `input` and `select`) are restated on the tokens. Their
inline font sizes of 11 to 14 px and small buttons remain until each page moves to `components/ui`. Delete the
bridge once no screen uses it.

## How to convert a page

1. Read the page and its test in `frontend/__tests__/` first. Note every API call, state, role check and
   redirect; these stay exactly as they are.
2. Frame: keep `<Nav />` (or `PortalPage`) and put the body in `PageContainer` (`width="narrow"` for forms),
   with one `PageHeader` holding the page's `h1`, description and actions.
3. Replace inline `style={{...}}` and the old classes (`card`, `btn`, `badge-*`, `nav-link`, bare `input` and
   `select`) with components: `Card`, `Button` or `ButtonLink`, `Badge` or `RiskBadge`, `Tabs`, `Field` with
   `Input`, `Select` or `Textarea`, `Checkbox`, `DataTable`, `Alert`, `Stat`. Use `Stack`, `Cluster`, `Grid` and
   `FilterBar` for layout. Anything left over goes in a `ui-` class in `ui.css` that uses tokens only: no hex
   values, pixel font sizes or millisecond durations in the page.
4. States: `Skeleton` while loading, `Alert` for failures, an `EmptyState` (or the table's) for no data,
   `ConfirmDialog` before anything destructive, a toast after a successful action.
5. Status and risk always show words and an icon; text no smaller than 14 px; every target at least 44 px.
6. Keep behaviour and tests: change no API call, route or permission. Existing tests must pass unchanged;
   when a selector truly has to change (a role or name the new markup gives differently), change only that and
   say why in the PR. Add a test for any new interaction.
7. Check: `npx tsc --noEmit`, `npx vitest run`, `node scripts/check-contrast.mjs` (when you add a colour pair),
   `npx next build`, and a look at 375, 768 and 1280 px in both themes. Then run `npm run e2e:audit` (the
   Playwright audit from PR #72) once and compare the page's row with `docs/ui/baseline-2026-11-29/summary.md`.
8. Move the route from "Still on inline styles" to "Moved" in the migration status below, in the same PR.

## Checks

From `frontend/`:

```
npx tsc --noEmit                   # type check (CI runs it)
npx vitest run                     # all tests, including __tests__/ui
node scripts/check-contrast.mjs    # prints every pair and ratio, exits 1 under AA
npx next build
npm run e2e:audit                  # Playwright audit of the 24 routes, compare with docs/ui/baseline-2026-11-29
```

The same run reports the rule checks C1 to C18 from [rules.md](rules.md) per page; compare them with
`docs/ui/before-checks-2026-11-29/summary.md`.
