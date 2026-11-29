import fs from 'node:fs';
import path from 'node:path';
import type { AxeViolation, DomMetrics } from './metrics';
import { PAGES, VIEWPORTS } from './pages';
import { DENIED_DIR, FRONTEND_DIR, OUT_DIR, RAW_DIR } from './paths';

type Denied = {
  route: string; role: string; finalPath: string; outcome: string; heading: string; wayBack: boolean; phi: string[];
  problems: string[]; calls: string[]; unmocked: string[]; c17: string[];
};
type Result = DomMetrics & {
  clsLoads: number[]; path: string; role: string; note: string; width: number; finalPath: string; screenshot: string;
  axe: AxeViolation[]; unmocked: string[]; pageErrors: string[]; browserVersion: string;
  checks?: any; denied?: Denied[]; ruleCounts?: Record<string, number | null>;
};

const IMPACTS = ['critical', 'serious', 'moderate', 'minor'] as const;
const DESKTOP = 1280;
const MOBILE = 375;

const axeNodes = (r: Result | undefined, impact: string) =>
  r ? r.axe.filter(v => v.impact === impact).reduce((s, v) => s + v.nodes, 0) : 0;
const route = (p: string) => p.split('?')[0];
const num = (v: number | null | undefined) => (v === null || v === undefined ? '-' : String(v));

function rowsByPage(results: Result[]) {
  return PAGES.map(pg => {
    const at = (w: number) => results.find(r => r.path === pg.path && r.width === w);
    return { pg, at, all: VIEWPORTS.map(v => at(v.width)).filter(Boolean) as Result[] };
  }).filter(r => r.all.length > 0);
}

// The overview: one row per page and a totals row. Printed by every run and written to summary.md.
export function overviewTable(results: Result[]): string {
  const head = '| Page | Role | axe critical | axe serious | axe moderate | axe minor | Contrast fails | Min font px | Tap < 44 px | Overflow px @375 | CLS median (worst width) |\n'
    + '| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |';
  const t = { axe: [0, 0, 0, 0], contrast: 0, font: Infinity, tap: 0, overflowPages: 0, overflowMax: 0, cls: 0 };
  const lines = rowsByPage(results).map(({ pg, at, all }) => {
    const d = at(DESKTOP);
    const m = at(MOBILE);
    const axe = IMPACTS.map(i => axeNodes(d, i));
    axe.forEach((n, i) => { t.axe[i] += n; });
    const fonts = all.map(r => r.minFontPx).filter((v): v is number => v !== null);
    const font = fonts.length ? Math.min(...fonts) : null;
    const cls = Math.max(...all.map(r => r.cls));
    t.contrast += d?.contrastFailures ?? 0;
    if (font !== null) t.font = Math.min(t.font, font);
    t.tap += m?.tapUnder44 ?? 0;
    if (m && m.overflowPx > 0) { t.overflowPages++; t.overflowMax = Math.max(t.overflowMax, m.overflowPx); }
    t.cls = Math.max(t.cls, cls);
    const label = `\`${route(pg.path)}\`${pg.note ? ` (${pg.note})` : ''}`;
    return `| ${label} | ${pg.role} | ${axe.join(' | ')} | ${num(d?.contrastFailures)} | ${num(font)} | ${num(m?.tapUnder44)} | ${num(m?.overflowPx)} | ${cls.toFixed(4)} |`;
  });
  const total = `| Totals (${lines.length} pages) | | ${t.axe.join(' | ')} | ${t.contrast} | ${t.font === Infinity ? '-' : t.font} | ${t.tap} | `
    + `${t.overflowPages} pages, max ${t.overflowMax} | ${t.cls.toFixed(4)} |`;
  return [head, ...lines, total].join('\n');
}

// ---- Rule checks C1 to C18 (docs/ui/rules.md): counts per page. They report; they do not fail the run yet. ----

export const CHECKS: { id: string; what: string; how: string }[] = [
  { id: 'C1', what: 'axe WCAG A and AA', how: `axe-core run with only the WCAG 2.0, 2.1 and 2.2 A and AA tags at ${DESKTOP} px; elements with a violation, all impacts.` },
  { id: 'C2', what: 'PHI leak', how: 'Every mocked response the page got (except /auth/me) and the whole DOM (hidden text and attribute values included) at '
    + `${DESKTOP} px, against the role's forbidden fields (FIELD_GROUPS from backend/app/services/visibility.py minus the role's field groups; `
    + 'a key with a null or empty value is not a leak) and seeded patient last names and emails the role may not see. Count of findings.' },
  { id: 'C3', what: 'Forbidden actions present', how: 'Buttons and links whose name starts with an action the role lacks the permission for (approve, reject, modify, '
    + 'flag for review, invite staff, add patient, schedule, prescribe, sign or discontinue; see e2e/rbac.ts). Disabled ones count.' },
  { id: 'C4', what: 'Disabled without reason', how: 'Visible disabled controls with no aria-describedby text and no text right after them.' },
  { id: 'C5', what: 'Role indicator', how: 'Missing items: role label or user name not in the header; on admin pages, no "De-identified view" text. Not run signed out.' },
  { id: 'C6', what: 'Denied routes', how: 'Each route in FORBIDDEN_ROUTES (e2e/rbac.ts) opened directly by each role that may not use it. Passes on a redirect away '
    + 'or a heading containing "not available" with a link to the role home, and no forbidden data served or shown. Count of failing role visits.' },
  { id: 'C7', what: 'Targets under 44 px', how: `Like "Tap < 44 px" at ${MOBILE} px, but links inside running text are left out.` },
  { id: 'C8', what: 'Focus indicator', how: `Tab through up to 40 stops at ${DESKTOP} px; stops with no outline of 2 px or more and no box-shadow ring with a spread of 2 px or more (checked at once, then again after 250 ms).` },
  { id: 'C9', what: 'Motion under reduced motion', how: 'Page loaded with prefers-reduced-motion: reduce; elements with an animation or transition longer than 0.01 s, loaders (role=progressbar, spin or loader classes) excepted.' },
  { id: 'C10', what: 'Style tells', how: 'Elements with transition: all (non-zero duration), background-clip: text, backdrop-filter, or an infinite animation that is not a loader.' },
  { id: 'C11', what: 'Token drift', how: 'Distinct computed colors (text, background, visible borders, SVG fill and stroke) that match no --color-* token of the current theme.' },
  { id: 'C12', what: 'Form error flow', how: 'First form with a text field, submitted as loaded: failed items among submit enabled at rest, error summary with links to fields, '
    + 'aria-invalid on a field, title starting with "Error:", focus moved off the submit button. Blank when the page has no such form.' },
  { id: 'C13', what: 'Tables', how: 'Per table: missing caption, th without scope, body rows whose first cell is not a th, numeric cells not right-aligned (one issue per kind per table).' },
  { id: 'C14', what: 'Headings, lang, title', how: 'One each for: not exactly one h1, every skipped heading level, no lang on html, a title shared with another route.' },
  { id: 'C15', what: 'Reflow', how: 'Horizontal scroll at 320 x 640 and at 1280 x 800 with 200% zoom (a 640 x 400 CSS viewport): 0, 1 or 2.' },
  { id: 'C16', what: 'Alerts', how: `Visible alert banners (role=alert or the Alert component) above 2, at ${DESKTOP} px.` },
  { id: 'C17', what: 'PHI in URLs or title', how: 'Seeded patient names and emails in any page or request URL of the visit, or in the title.' },
  { id: 'C18', what: 'Emoji and placeholder labels', how: 'Emoji in nav and buttons, and fields with a placeholder but no label element or aria-labelledby.' },
];

function ruleCounts(at: (w: number) => Result | undefined, denied: Denied[], dupTitles: Set<string>): Record<string, number | null> {
  const d = at(DESKTOP)?.checks;
  const m = at(MOBILE)?.checks;
  if (!d) return {};
  return {
    C1: (d.c1 || []).reduce((n: number, v: AxeViolation) => n + v.nodes, 0),
    C2: d.c2.length,
    C3: d.c3.length,
    C4: d.c4.length,
    C5: at(DESKTOP)!.role === 'anonymous' ? null : d.c5.length,
    C6: denied.length ? denied.filter(x => x.problems.length).length : null,
    C7: m ? m.c7.count : null,
    C8: d.c8 ? d.c8.missing.length : null,
    C9: d.c9 ? d.c9.length : null,
    C10: d.c10.length,
    C11: d.c11.colors.length,
    C12: d.c12 ? d.c12.failed.length : null,
    C13: d.c13.issues.length,
    C14: (d.c14.h1 === 1 ? 0 : 1) + d.c14.skipped.length + (d.c14.lang ? 0 : 1) + (dupTitles.has(d.c14.title) ? 1 : 0),
    C15: d.c15 ? (d.c15.at320 > 0 ? 1 : 0) + (d.c15.zoom200 > 0 ? 1 : 0) : null,
    C16: Math.max(0, d.c16.alerts - 2),
    C17: d.c17.length,
    C18: d.c18.length,
  };
}

export function checksTable(results: Result[]): string {
  const ids = CHECKS.map(c => c.id);
  const head = `| Page | Role | ${ids.join(' | ')} |\n| --- | --- | ${ids.map(() => '---:').join(' | ')} |`;
  const sum: Record<string, number> = {};
  const failing: Record<string, number> = {};
  const lines = rowsByPage(results).map(({ pg, at }) => {
    const c = at(DESKTOP)?.ruleCounts || {};
    for (const id of ids) {
      const v = c[id];
      if (typeof v === 'number') { sum[id] = (sum[id] || 0) + v; if (v > 0) failing[id] = (failing[id] || 0) + 1; }
    }
    return `| \`${route(pg.path)}\` | ${pg.role} | ${ids.map(id => num(c[id])).join(' | ')} |`;
  });
  return [head, ...lines,
    `| Total | | ${ids.map(id => String(sum[id] || 0)).join(' | ')} |`,
    `| Pages failing | | ${ids.map(id => String(failing[id] || 0)).join(' | ')} |`].join('\n');
}

function deniedTable(denied: Denied[]): string {
  const rows = [...denied].sort((a, b) => a.role.localeCompare(b.role) || a.route.localeCompare(b.route));
  return ['| Role | Route | Outcome | Lands on | Problems |', '| --- | --- | --- | --- | --- |',
    ...rows.map(d => `| ${d.role} | \`${d.route}\` | ${d.outcome} | \`${d.finalPath}\` | ${d.problems.length ? d.problems.join('; ') : 'none'} |`)].join('\n');
}

function checkDetail(r: Result | undefined, m: Result | undefined): string[] {
  const c = r?.checks;
  if (!c || !r!.ruleCounts) return [];
  const show = (items: string[]) => items.slice(0, 3).map(s => `\`${s.replace(/`/g, "'")}\``).join(', ') + (items.length > 3 ? `, and ${items.length - 3} more` : '');
  const detail: Record<string, string[]> = {
    C1: (c.c1 || []).map((v: AxeViolation) => `${v.id} (${v.impact}, ${v.nodes})`),
    C2: c.c2, C3: c.c3, C4: c.c4, C5: c.c5 || [],
    C6: (r!.denied || []).filter(d => d.problems.length).map(d => `${d.role}: ${d.problems.join('; ')}`),
    C7: m?.checks?.c7.samples || [], C8: c.c8?.missing || [], C9: c.c9 || [], C10: c.c10, C11: c.c11.colors,
    C12: c.c12?.failed || [], C13: c.c13.issues,
    C14: [...(c.c14.h1 === 1 ? [] : [`${c.c14.h1} h1`]), ...c.c14.skipped, ...(c.c14.lang ? [] : ['no lang']), `title "${c.c14.title}"`],
    C15: c.c15 ? [`${c.c15.at320} px at 320`, `${c.c15.zoom200} px at 200% zoom`] : [],
    C16: c.c16.samples, C17: c.c17, C18: c.c18,
  };
  const out = CHECKS.filter(k => (r!.ruleCounts![k.id] ?? 0) > 0).map(k => `- ${k.id} ${k.what} (${r!.ruleCounts![k.id]}): ${show(detail[k.id])}`);
  return out.length ? ['Rule checks with findings:', '', ...out, ''] : ['Rule checks: no findings.', ''];
}

function pageSection(pg: (typeof PAGES)[number], at: (w: number) => Result | undefined, all: Result[]): string {
  const out = [`### \`${route(pg.path)}\` as ${pg.role}`, ''];
  if (pg.path.includes('?') || pg.note || pg.session) {
    out.push(`Opened as \`${pg.path}\`${pg.session ? ` with sessionStorage ${JSON.stringify(pg.session)}` : ''}`
      + `${pg.expect ? `; it lands on \`${pg.expect}\`` : ''}.`, '');
  }
  out.push('| Width | axe critical / serious / moderate / minor | Contrast fails | Min font px | Tap < 44 px | Tap < 24 px | Overflow px | CLS median (range) |',
    '| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |');
  for (const r of all) {
    out.push(`| ${r.width} | ${IMPACTS.map(i => axeNodes(r, i)).join(' / ')} | ${r.contrastFailures} | ${num(r.minFontPx)} | `
      + `${r.tapUnder44} of ${r.tapTargets} | ${r.tapUnder24} | ${r.overflowPx} | ${r.cls.toFixed(4)} (${Math.min(...r.clsLoads).toFixed(4)} to ${Math.max(...r.clsLoads).toFixed(4)}) |`);
  }
  const d = at(DESKTOP);
  if (d && d.axe.length) {
    out.push('', `axe rules failed at ${DESKTOP} px: `
      + d.axe.map(v => `\`${v.id}\` (${v.impact}, ${v.nodes} element${v.nodes === 1 ? '' : 's'})`).join(', ') + '.');
  }
  const m = at(MOBILE);
  if (m && m.overflowing.length) out.push('', `Wider than ${MOBILE} px: ${m.overflowing.slice(0, 3).map(s => `\`${s}\``).join(', ')}.`);
  out.push('', `Screenshots: ${all.map(r => `[${r.width}](${r.screenshot})`).join(', ')}.`, '');
  out.push(...checkDetail(d, m));
  return out.join('\n');
}

export function summary(results: Result[], denied: Denied[] = []): string {
  const browser = results[0]?.browserVersion || 'unknown';
  const pkg = (name: string) => {
    try { return JSON.parse(fs.readFileSync(path.join(FRONTEND_DIR, 'node_modules', name, 'package.json'), 'utf8')).version; } catch { return 'unknown'; }
  };
  const title = process.env.E2E_TITLE || 'UI audit';
  return [
    `# ${title}`,
    '',
    `Generated ${new Date().toISOString().slice(0, 10)} by the Playwright audit in \`frontend/e2e/\`. `
      + `Playwright ${pkg('@playwright/test')}, Chromium ${browser} (headless, audio muted), axe-core ${pkg('axe-core')}, `
      + `Next.js ${pkg('next')} production build (\`next build\` then \`next start\`).`,
    '',
    'Reproduce: `cd frontend && npm run e2e:baseline` (writes this folder) or `npm run e2e:audit` (prints the same table and '
      + 'writes to `frontend/e2e/.output/`, which git ignores).',
    '',
    '## How each number is measured',
    '',
    '- Every API call is answered by Playwright route interception from a fixed synthetic fixture for the page\'s role '
      + '(`frontend/e2e/fixtures/`). The signed-in state is the one `lib/api.ts` `login()` writes: `token`, `role`, `name` '
      + 'and `demo` in localStorage. A call with no fixture route, a redirect away from the page or an uncaught page error fails the run.',
    `- Viewports: ${VIEWPORTS.map(v => `${v.width} x ${v.height}`).join(', ')} CSS px, device scale 1, locale en-US, time zone UTC. `
      + 'Each page loads in a fresh browser context, waits for network idle plus 1.5 s, then is measured and given a full-page screenshot.',
    `- axe: \`axe.run\` with default rules (WCAG 2.x A and AA plus best practices). Columns count affected elements by impact, at ${DESKTOP} px.`,
    `- Contrast fails: text elements (and form fields) whose WCAG contrast ratio is below 4.5:1, or 3:1 for text of 24 px and up `
      + `or 18.66 px bold and up. The background is the composite of ancestor background colors; text over a background image `
      + `or gradient is skipped and counted as unknown in results.json. Disabled controls are exempt. Counted at ${DESKTOP} px.`,
    '- Min font px: the smallest computed font size of any visible text, at any of the three widths (SVG chart labels included).',
    `- Tap < 44 px: visible links, buttons, form fields and other focusable or clickable elements whose box is under 44 px wide `
      + `or tall, at ${MOBILE} px. Inline text links count too. The per-page tables also give the 24 px (WCAG 2.2 AA) count.`,
    `- Overflow px @${MOBILE}: how far the document is wider than the ${MOBILE} px viewport (0 means no horizontal scroll).`,
    '- CLS: cumulative layout shift from a PerformanceObserver installed before load (largest session window, as Chrome '
      + 'reports it), measured to the end of the settle wait. API responses wait a fixed 300 ms so data lands after the first '
      + 'paint. Shift still depends on which frame each response lands in, so every page and width is loaded 3 times and the '
      + 'median is kept; the per-page tables give the range. The overview shows the largest median of the three widths. '
      + 'Between two runs of this harness some pages moved by up to about 0.2 (for example `/dashboard/patients` at 1280 px), '
      + 'so treat smaller CLS differences as noise.',
    '',
    'Full per-page detail (failing contrast samples with colors, small tap targets, overflowing elements, axe rules) is in `results.json`.',
    '',
    '## Overview',
    '',
    overviewTable(results),
    '',
    '## Rule checks C1 to C18',
    '',
    'Our own checks from `docs/ui/rules.md`, counted per page (the number of findings; `-` means not applicable). '
      + 'They report only and do not fail the run yet. Details per page are below and in `results.json` (`checks`, `ruleCounts`, `denied`).',
    '',
    ...CHECKS.map(c => `- ${c.id} ${c.what}: ${c.how}`),
    '',
    checksTable(results),
    '',
    '### Denied routes (C6)',
    '',
    deniedTable(denied),
    '',
    '## Per page',
    '',
    ...rowsByPage(results).map(({ pg, at, all }) => pageSection(pg, at, all)),
  ].join('\n');
}

// globalTeardown: merge the per-test files, write results.json and summary.md, print the overview.
export default function report() {
  if (!fs.existsSync(RAW_DIR)) return;
  const results: Result[] = fs.readdirSync(RAW_DIR).filter(f => f.endsWith('.json')).sort()
    .map(f => JSON.parse(fs.readFileSync(path.join(RAW_DIR, f), 'utf8')));
  if (!results.length) return;
  const denied: Denied[] = fs.existsSync(DENIED_DIR) ? fs.readdirSync(DENIED_DIR).filter(f => f.endsWith('.json')).sort()
    .map(f => JSON.parse(fs.readFileSync(path.join(DENIED_DIR, f), 'utf8'))) : [];
  // C6 belongs to the route; C14 needs every title to find the shared ones
  const titles = new Map<string, Set<string>>();
  for (const r of results) {
    if (r.width !== DESKTOP || !r.checks) continue;
    titles.set(r.checks.c14.title, (titles.get(r.checks.c14.title) || new Set()).add(r.finalPath));
  }
  const dupTitles = new Set([...titles].filter(([, routes]) => routes.size > 1).map(([t]) => t));
  for (const { pg, at } of rowsByPage(results)) {
    const d = at(DESKTOP);
    if (!d) continue;
    d.denied = denied.filter(x => x.route === route(pg.path));
    d.ruleCounts = ruleCounts(at, d.denied, dupTitles);
  }
  fs.writeFileSync(path.join(OUT_DIR, 'results.json'), JSON.stringify(results, null, 2) + '\n');
  fs.writeFileSync(path.join(OUT_DIR, 'summary.md'), summary(results, denied) + '\n');
  fs.rmSync(RAW_DIR, { recursive: true, force: true });
  console.log(`\n${overviewTable(results)}\n\n${checksTable(results)}\n\nWritten to ${path.relative(process.cwd(), OUT_DIR) || '.'}/summary.md\n`);
}
