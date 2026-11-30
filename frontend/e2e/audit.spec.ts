import fs from 'node:fs';
import path from 'node:path';
import { type Browser, type Page, expect, test } from '@playwright/test';
import { homeFor, roleLabel } from '../lib/roles';
import { FIXTURES } from './fixtures';
import {
  type AxeViolation, focusIndicator, formState, installClsObserver, measureChecks, measureDom, measureMotion,
} from './metrics';
import { mockApi } from './mockApi';
import { type AuditPage, PAGES, VIEWPORTS, slug } from './pages';
import { DENIED_DIR, RAW_DIR, SHOT_DIR } from './paths';
import { ALL_SEEDED, FORBIDDEN_ROUTES, forbiddenActions, forbiddenKeys, forbiddenSeeded, leaksInJson, seededIn } from './rbac';

const AXE_SCRIPT = require.resolve('axe-core');
// layout shift depends on frame timing, so each page is loaded this many times and the median is kept
const CLS_LOADS = 3;
// C1 runs axe on these tags only (WCAG 2.0, 2.1 and 2.2, levels A and AA)
const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22a', 'wcag22aa'];
// the rule checks that need extra loads or interaction run once per page, at this width
const CHECK_WIDTH = 1280;
const TAB_STOPS = 40;

// the 1280 px run adds five loads, a tab walk and a form submit; slow machines need the headroom
test.setTimeout(300_000);

type LoadOptions = { reducedMotion?: 'reduce' };

// a fresh context signed in as the page's role, with the API mocked, loaded and settled
async function load(browser: Browser, baseURL: string, pg: AuditPage, viewport: { width: number; height: number }, opts: LoadOptions = {}) {
  const context = await browser.newContext({ viewport, baseURL, locale: 'en-US', timezoneId: 'UTC', reducedMotion: opts.reducedMotion });
  const served: { path: string; body: unknown }[] = [];
  const unmocked = await mockApi(context, new URL(baseURL).origin, FIXTURES[pg.role], served);
  if (pg.session) {
    await context.addInitScript(entries => {
      for (const [k, v] of Object.entries(entries)) sessionStorage.setItem(k, v);
    }, pg.session);
  }
  await context.addInitScript(installClsObserver);
  const page = await context.newPage();
  const pageErrors: string[] = [];
  const urls: string[] = [];
  page.on('pageerror', e => pageErrors.push(e.message));
  page.on('request', r => urls.push(r.url()));
  page.on('framenavigated', f => { if (f === page.mainFrame()) urls.push(f.url()); });
  await page.goto(pg.path, { waitUntil: 'networkidle' });
  // let debounced fetches, chart animations and late layout shifts finish
  await page.waitForTimeout(1500);
  for (const step of pg.steps || []) {
    await page.getByRole(step.role, { name: step.name, exact: true }).click();
    await page.waitForTimeout(step.settleMs ?? 500);   // the tab's content or the dialog has rendered and settled
  }
  return { context, page, unmocked, pageErrors, served, urls };
}

async function axeRun(page: Page, tags?: string[]): Promise<AxeViolation[]> {
  await page.addScriptTag({ path: AXE_SCRIPT });
  return page.evaluate(async t => {
    const res = await (window as any).axe.run(document, t ? { runOnly: { type: 'tag', values: t }, resultTypes: ['violations'] } : { resultTypes: ['violations'] });
    return res.violations.map((v: any) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help }));
  }, tags);
}

// C2 on what the role was served and shown; C17 on the URLs and title of the visit
function phiFindings(role: string, served: { path: string; body: unknown }[], domText: string) {
  const keys = forbiddenKeys(role);
  const seeded = forbiddenSeeded(role);
  const out: string[] = [];
  for (const s of served) {
    if (s.path === '/auth/me') continue;
    for (const l of leaksInJson(s.body, keys, seeded)) out.push(`response ${s.path}: ${l}`);
  }
  for (const l of seededIn(domText, seeded)) out.push(`page: ${l}`);
  return [...new Set(out)];
}
function urlTitleFindings(urls: string[], title: string) {
  const out = new Set<string>();
  for (const u of urls) {
    let text = u;
    try { text = decodeURIComponent(u); } catch { /* keep raw */ }
    for (const l of seededIn(text, ALL_SEEDED, true)) out.add(`url ${new URL(u).pathname}: ${l}`);
  }
  for (const l of seededIn(title, ALL_SEEDED, true)) out.add(`title: ${l}`);
  return [...out];
}

// C8: tab through the page and record focus stops that show no outline or ring of at least 2 px
async function tabCheck(page: Page) {
  const stops: string[] = [];
  const missing: string[] = [];
  await page.locator('body').click({ position: { x: 1, y: 1 } }).catch(() => {});
  for (let i = 0; i < TAB_STOPS; i++) {
    await page.keyboard.press('Tab');
    let f = await page.evaluate(focusIndicator);
    if (!f) break;
    if (!f.ok) { await page.waitForTimeout(250); f = (await page.evaluate(focusIndicator)) || f; }
    if (stops.length && f.el === stops[0]) break; // wrapped round
    stops.push(f.el);
    if (!f.ok) missing.push(f.el);
  }
  return { stops: stops.length, missing };
}

// C12: submit the first form that has a text field, as loaded (empty), and look for the error flow
async function formCheck(page: Page) {
  const form = page.locator('form').filter({ has: page.locator('input:not([type=hidden]):not([type=checkbox]):not([type=radio]), textarea') }).first();
  if (!(await form.count()) || !(await form.isVisible())) return null;
  const submit = form.locator('button[type=submit], input[type=submit], button:not([type])').first();
  if (!(await submit.count())) return null;
  const disabledAtRest = await submit.isDisabled();
  if (!disabledAtRest) {
    await submit.click({ timeout: 3000 }).catch(() => {});
    await page.waitForTimeout(1000);
  }
  const st = await page.evaluate(formState);
  const failed: string[] = [];
  if (disabledAtRest) failed.push('submit disabled at rest');
  if (!st.summaryLinks) failed.push('no error summary with links to the fields');
  if (!st.invalid) failed.push('no aria-invalid field');
  if (!st.titleError) failed.push('title does not start with "Error:"');
  if (st.focus === 'body' || st.onSubmit) failed.push(`focus not moved (on ${st.focus})`);
  return { failed, ...st };
}

async function overflowAt(browser: Browser, baseURL: string, pg: AuditPage, viewport: { width: number; height: number }) {
  const v = await load(browser, baseURL, pg, viewport);
  const px = await v.page.evaluate(() => Math.max(0, Math.max(document.documentElement.scrollWidth, document.body.scrollWidth) - document.documentElement.clientWidth));
  await v.context.close();
  return px;
}

for (const pg of PAGES) {
  for (const vp of VIEWPORTS) {
    const name = `${slug(pg.path)}-${vp.width}`;
    test(`${pg.path.split('?')[0]} as ${pg.role} @${vp.width}`, async ({ browser, baseURL }) => {
      const { context, page, unmocked, pageErrors, served, urls } = await load(browser, baseURL!, pg, vp);
      const finalPath = new URL(page.url()).pathname;

      const dom = await page.evaluate(measureDom);
      const axe = await axeRun(page);
      await page.screenshot({ path: path.join(SHOT_DIR, `${name}.png`), fullPage: true, animations: 'disabled' });

      // rule checks C1 to C18: they report and never fail the test
      const me = FIXTURES[pg.role].me;
      const raw = await page.evaluate(measureChecks, {
        actions: me ? forbiddenActions(pg.role) : [],
        roleLabel: me ? roleLabel(me.role) : null,
        userName: me ? me.name : null,
        admin: pg.role === 'admin',
      });
      const { domText, ...pageChecks } = raw;
      const checks: Record<string, unknown> = {
        ...pageChecks,
        c2: phiFindings(pg.role, served, domText),
        c17: urlTitleFindings(urls, raw.title),
      };
      // the load-time state is what the existing gates judge; the form check below may add calls and errors
      const unmockedAtLoad = [...unmocked];
      const pageErrorsAtLoad = [...pageErrors];
      if (vp.width === CHECK_WIDTH) {
        checks.c1 = await axeRun(page, WCAG_TAGS);
        checks.c8 = await tabCheck(page);
        checks.c12 = await formCheck(page);
      }
      await context.close();

      const clsLoads = [dom.cls];
      for (let i = 1; i < CLS_LOADS; i++) {
        const again = await load(browser, baseURL!, pg, vp);
        clsLoads.push(await again.page.evaluate(() => Math.round(((window as any).__cls || 0) * 10000) / 10000));
        await again.context.close();
      }
      const cls = [...clsLoads].sort((a, b) => a - b)[Math.floor(clsLoads.length / 2)];

      if (vp.width === CHECK_WIDTH) {
        const calm = await load(browser, baseURL!, pg, vp, { reducedMotion: 'reduce' });
        checks.c9 = await calm.page.evaluate(measureMotion);
        await calm.context.close();
        // 320 px wide, and 1280 x 800 at 200% zoom (the same CSS viewport as 640 x 400)
        checks.c15 = { at320: await overflowAt(browser, baseURL!, pg, { width: 320, height: 640 }),
          zoom200: await overflowAt(browser, baseURL!, pg, { width: 640, height: 400 }) };
      }

      fs.mkdirSync(RAW_DIR, { recursive: true });
      fs.writeFileSync(path.join(RAW_DIR, `${name}.json`), JSON.stringify({
        path: pg.path, role: pg.role, note: pg.note || '', width: vp.width, finalPath,
        screenshot: `screenshots/${name}.png`, browserVersion: browser.version(), axe, ...dom, cls, clsLoads,
        unmocked: unmockedAtLoad, pageErrors: pageErrorsAtLoad, checks,
      }, null, 2));

      expect(unmockedAtLoad, 'API calls with no fixture route').toEqual([]);
      expect(finalPath, 'page redirected away: auth state or fixture is wrong').toBe(pg.expect ?? pg.path.split('?')[0]);
      expect(pageErrorsAtLoad, 'uncaught errors in the page').toEqual([]);
    });
  }
}

// C6: each route a role may not use, opened directly as that role. Passing today: a redirect away, or a
// heading that says the page is "not available" (the shared denied state) with a link back. Reports only.
for (const [role, routes] of Object.entries(FORBIDDEN_ROUTES)) {
  for (const route of routes) {
    test(`denied ${route} as ${role}`, async ({ browser, baseURL }) => {
      const pg: AuditPage = { path: route, role };
      const { context, page, served, unmocked, urls } = await load(browser, baseURL!, pg, { width: CHECK_WIDTH, height: 800 });
      const finalPath = new URL(page.url()).pathname;
      const state = await page.evaluate(() => {
        const heading = Array.from(document.querySelectorAll('h1, h2, h3, [role=heading]'))
          .find(h => /not available/i.test(h.textContent || ''));
        const text = /not available for your role|not available|access denied|not allowed/i.test(document.body.innerText);
        const links = Array.from(document.querySelectorAll('main a[href], [role=main] a[href], a[href]'))
          .map(a => (a as HTMLAnchorElement).getAttribute('href') || '');
        return { heading: heading ? (heading.textContent || '').trim().slice(0, 80) : '', text, links, title: document.title };
      });
      const domText = await page.evaluate(() => document.body.textContent || '');
      await context.close();

      const redirected = finalPath !== route;
      const wayBack = role === 'anonymous' || state.links.includes(homeFor(role));
      const outcome = redirected ? 'redirect' : state.heading ? 'denied heading' : state.text ? 'message without heading' : 'no denied state';
      const problems: string[] = [];
      if (!redirected && !state.heading) problems.push(outcome);
      if (!redirected && state.heading && !wayBack) problems.push('no link back to the role home');
      const phi = phiFindings(role, served, domText);
      problems.push(...phi);
      fs.mkdirSync(DENIED_DIR, { recursive: true });
      fs.writeFileSync(path.join(DENIED_DIR, `${role}-${slug(route)}.json`), JSON.stringify({
        route, role, finalPath, outcome, heading: state.heading, wayBack, phi, problems,
        calls: served.map(s => s.path), unmocked, c17: urlTitleFindings(urls, state.title),
      }, null, 2));
    });
  }
}
