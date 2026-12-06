# PredictiveCare UI rules (best of 11 reference repos, 2026-11-29)

Read-only review of shallow clones; nothing was run, built or installed. Rules are in our own words. The clones now live outside the project tree (session scratchpad, re-downloadable) because three of them ship Claude Code settings or hooks.

## Sources used

| Repo | Use | Why |
|---|---|---|
| CMSgov/design-system (HealthCare.gov, Medicare.gov) | high | 508-grade forms, error summary, alert budget, tables, idle timeout. Patterns only, never the federal headers, logos or themes |
| ourfuturehealth/design-system-toolkit (NHS.UK fork) | high | Error summary with "Error:" title, care-card urgency levels, summary lists, tags, focus outline. Patterns only, no NHS/OFH identity |
| nutlope/hallmark | high | Eight-state table, field recipe, honest charts, undo over confirm, disabled says why. Its marketing word budget is not for app screens; never run its scripts |
| pbakaus/impeccable | high (guidance only) | "Operate" mode: one sans, fixed rem scale, motion only for state, skeletons, distinct 403 state. Its .claude hooks download a binary: never open a session in it |
| bitjaru/styleseed | medium | Public-service recipe: flat flow, strong boundaries, plain language, keep entered data. Skip skins/ (real company looks) |
| funboy322/avoid-ai-design | medium | Removal list of generated-look tells. Ignore its "system font and blue are tells" advice |
| travisjneuman/.claude frontend-enhancer | low | Generic checklist only. Its settings.json bypasses permissions: never copy |
| dembrandt, Elric412 (no license), OpenClaw (no license file), JuneYaooo | skip | Brand copying and bot evasion; anti-usability rules; not UI and remote installers; link list pushing unattended installs |

## Rules (41)

Anti-slop
1. No gradient text, purple-to-blue gradients, glow shadows, decorative blobs or glass blur.
2. No card inside a card; one container recipe; tables, not card grids, for lists of records.
3. No invented figures, trend arrows or sample stats; every number from the API with unit and time window.
4. No emoji as icons; one icon set at one stroke weight; an icon never replaces a critical word.
5. No pulsing dots, count-up numbers, typing headlines or hover lift on every card.
6. No eyebrow labels or tracked all-caps; sentence case for headings, table heads and tags.

Clinical layout and data hierarchy
7. One filled primary button per region; secondary outlined; destructive never the visual default.
8. Every patient-context page has a fixed identity strip (name, age, allergies by role; MRN only for admin).
9. Single facts in `<dl>` summary lists with action links carrying hidden context ("Change dose for metformin").
10. One sans family (system font fine), fixed rem scale ratio 1.125 to 1.2, body at least 16 px, no fluid headings.
11. Every clinical value beside its unit, reference range and timestamp, in tabular numerals.
12. Charts: one y-axis, bars from zero, no pie, donut or gauge; one accent series; over 7 categories means a table.

Forms and validation
13. Visible label above every field; placeholder only shows a format; required carries a word plus aria-required.
14. Submit never disabled at rest (only while in flight); entered data kept after an error.
15. Failed submit: error summary at top linking to each field, inline errors, "Error:" at the start of the title, focus moved.
16. Error text says what to do, sentence case, no "please" or "oops"; outside the label, tied by aria-describedby and aria-invalid; never color alone.
17. Date of birth and other memorable dates as day, month, year inputs, not a picker.

Tables and dense data
18. Real `<table>` with `<caption>` and `th scope`; first cell a row header; no layout tables.
19. Numeric columns right-aligned in tabular numerals.
20. Horizontal rules only, heads that do not wrap; on narrow screens restack rows or pin the naming and action columns.
21. Four data states everywhere: loading skeleton, empty (what belongs here plus one action), error (what broke plus retry), full. Filters, sort and page in the URL.

Status, alerts and risk
22. At most 2 alert banners per screen, only about the current task.
23. One fixed risk scale (Routine, Urgent, Critical), shown as word plus icon plus color everywhere.
24. Red only for real urgent or critical states; normal stays neutral.
25. Tags are adjectives, one color per status, never links or verbs, only where the state can change.
26. Irreversible clinical actions (sign, approve, discontinue) confirm with the patient and item named; reversible ones run at once with Undo.

Accessibility (Section 508, WCAG 2.2 AA)
27. Zero axe WCAG 2.2 AA violations on every page in every role.
28. Focus-visible outline at least 2 px with 3:1 contrast, instant; never outline none without a replacement.
29. Targets at least 44 x 44 CSS px, larger on patient pages; small icon buttons get an expanded hit area.
30. Skip link, one h1, heading levels one step at a time, lang, unique title; DOM order matches visual order.
31. Reflow at 320 px and 200% zoom with no page-level horizontal scroll; dense tables scroll inside a bounded region.

Motion
32. Motion only shows state (feedback, open or close, loading), 150 to 250 ms; no page-load choreography or scroll reveals.
33. Animate only transform and opacity; never `transition: all`; never animate width, height, top or left.
34. Under reduced motion, non-essential motion stops and nothing depends on animation to appear; no infinite loops except loaders.

RBAC in the UI
35. Never fetch what a role may not see: the API returns a role-scoped payload; no forbidden field reaches the network or the DOM, not even hidden with CSS.
36. Actions a role can never take are absent, not disabled; disable only when the state blocks a permitted action, and say why next to it.
37. Role indicator (role plus user) in the header on every page; admin pages carry a persistent "De-identified view" banner.
38. Admin sees MRN; name, DOB and contact show as one consistent "Hidden" token; no Approve control ever, only "Flag for physician review" with a required reason, audited.
39. A direct URL to a page the role cannot use shows a 403-style state (what is restricted, what the role can do instead, a way back), distinct from empty; never blank or 404.
40. Sections a role cannot see are left out, not shown empty (a pharmacist's patient page has no diagnoses block).
41. PHI never in URLs, page titles, console logs or analytics; every PHI view audited server-side; idle-timeout warning with "extend" before logout.

## Our own automated checks (added to `npm run e2e:audit`, our code only)

| # | Check | Rule |
|---|---|---|
| C1 | axe WCAG 2.0/2.1/2.2 A and AA, every allowed page, all 7 roles, 0 violations | 27 |
| C2 | PHI leak matrix: every JSON response and final DOM text per role against that role's forbidden fields and seeded names | 35, 38 |
| C3 | Forbidden actions absent (count 0, not disabled), e.g. admin approve, sign, prescribe | 36 |
| C4 | Every disabled control has a reason (aria-describedby or adjacent text) | 36 |
| C5 | Role indicator in header; de-identified banner on admin pages | 37 |
| C6 | Each forbidden URL per role: 403 heading, way back, no PHI response during the visit | 35, 39 |
| C7 | Interactive elements at least 44 x 44 (links in running text excluded) | 29 |
| C8 | Tab through each page: focus outline or ring at least 2 px | 28 |
| C9 | Reduced motion: no animation or transition over 0.01 s except allow-listed loaders | 34 |
| C10 | Style tells: `transition: all`, `background-clip: text`, backdrop-filter, infinite animations | 1, 5, 33 |
| C11 | Token drift: computed colors not in our token set | 3 family |
| C12 | Form error flow: submit enabled at rest, summary links, aria-invalid, "Error:" title, focus moved | 14 to 16 |
| C13 | Tables: caption, th scope, numeric cells right-aligned | 18, 19 |
| C14 | One h1, no skipped levels, lang, unique titles | 30 |
| C15 | No horizontal scroll at 320 px and at 200% zoom | 31 |
| C16 | At most 2 alerts per page | 22 |
| C17 | No seeded names, DOBs or contacts in URLs, request URLs or titles | 41 |
| C18 | No emoji in nav and buttons; no placeholder-only labels | 4, 13 |

Clone commits: travisjneuman 8dc75bc, dembrandt 62f819b, Elric412 36863ac, hallmark 04977e1, impeccable 89dd7ea, styleseed 78d1e08, avoid-ai-design 60f5853, CMSgov 269a1ab, ourfuturehealth c791f9b, OpenClaw b1f9b6e, JuneYaooo 8054882.

## How to run

From `frontend/` (needs `npm ci` and `npx playwright install chromium` once; no backend, the API is mocked from `e2e/fixtures/`):

```
npm run e2e:audit
```

When another checkout may be running the audit at the same time, pick a port of your own
(`E2E_PORT=3297 npm run e2e:audit`; the default is 3100). If the port is taken the run stops rather than audit a server
that may be another checkout's code. To audit a server you started yourself, set `E2E_BASE_URL` instead.

It builds the app, opens the 25 routes as their audit role at 375, 768 and 1280 px, then opens every route in
`FORBIDDEN_ROUTES` (`e2e/rbac.ts`) as each role that may not use it. It prints the existing overview and a table of
C1 to C18 counts per page, and writes `summary.md` and `results.json` to `frontend/e2e/.output/` (git ignores it).
In `results.json`, the 1280 px entry of each page carries `ruleCounts`, the raw `checks` and the `denied` visits for C6.

The numbers before the page redo are in `docs/ui/before-checks-2026-11-29/`. To write a comparable folder:

```
E2E_OUT=../docs/ui/before-checks-2026-11-29 E2E_TITLE="Rule checks before the page redo" npx playwright test -c e2e/playwright.config.ts
```

The checks report only: none of them fails a test yet (the audit is not part of CI). The run still fails, as before,
on an unmocked API call, an unexpected redirect or an uncaught page error. Gating on C1 to C18 comes after the page
redo merges.

What the automation does not cover, or covers only in part:

- C1 runs on each page in its audit role, not in every role allowed to open it: the fixtures only answer the calls of that role.
- C6 accepts today's redirect away from a denied route as a pass, or a heading containing "not available" with a link to the
  role home. The portal pages' "not available for your role" message is not a heading, so it is reported as "message without heading".
  Routes whose access is not settled in code (for example `/dashboard` for staff) are not in the matrix.
- C2 and C17 match the seeded fixture data (last names, emails, keys from `FIELD_GROUPS`). The fixtures seed no date of birth
  or phone, so those are only caught as keys in a response, not as values on screen. The caregiver has no field groups;
  its own two routes send the inviting patient's first name and approved visits by design (FR-3.3.5), so those two keys
  (`OWN_ROUTE_KEYS` in `e2e/rbac.ts`) are not counted for it.
- C3 matches control names against the patterns in `e2e/rbac.ts`; a forbidden action with another wording is not caught.
- C12 submits only the first form with a text field, as loaded (empty). Multi-step flows are not driven.
- C11 compares against the `--color-*` tokens of the light theme (the audit's default).
- Rules without a check need review by eye, for example 2 to 6, 8, 9, 11, 12, 17, 20 to 26, 32, and in 41 the console logs,
  the server-side audit and the idle-timeout warning.
