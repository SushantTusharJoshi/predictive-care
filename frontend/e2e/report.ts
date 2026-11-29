import fs from 'node:fs';
import path from 'node:path';
import type { AxeViolation, DomMetrics } from './metrics';
import { PAGES, VIEWPORTS } from './pages';
import { FRONTEND_DIR, OUT_DIR, RAW_DIR } from './paths';

type Result = DomMetrics & {
  clsLoads: number[]; path: string; role: string; note: string; width: number; finalPath: string; screenshot: string;
  axe: AxeViolation[]; unmocked: string[]; pageErrors: string[]; browserVersion: string;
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
  return out.join('\n');
}

export function summary(results: Result[]): string {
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
  fs.writeFileSync(path.join(OUT_DIR, 'results.json'), JSON.stringify(results, null, 2) + '\n');
  fs.writeFileSync(path.join(OUT_DIR, 'summary.md'), summary(results) + '\n');
  fs.rmSync(RAW_DIR, { recursive: true, force: true });
  console.log(`\n${overviewTable(results)}\n\nWritten to ${path.relative(process.cwd(), OUT_DIR) || '.'}/summary.md\n`);
}
