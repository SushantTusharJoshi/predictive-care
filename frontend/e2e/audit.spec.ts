import fs from 'node:fs';
import path from 'node:path';
import { type Browser, expect, test } from '@playwright/test';
import { FIXTURES } from './fixtures';
import { type AxeViolation, installClsObserver, measureDom } from './metrics';
import { mockApi } from './mockApi';
import { type AuditPage, PAGES, VIEWPORTS, slug } from './pages';
import { RAW_DIR, SHOT_DIR } from './paths';

const AXE_SCRIPT = require.resolve('axe-core');
// layout shift depends on frame timing, so each page is loaded this many times and the median is kept
const CLS_LOADS = 3;

// a fresh context signed in as the page's role, with the API mocked, loaded and settled
async function load(browser: Browser, baseURL: string, pg: AuditPage, viewport: { width: number; height: number }) {
  const context = await browser.newContext({ viewport, baseURL, locale: 'en-US', timezoneId: 'UTC' });
  const unmocked = await mockApi(context, new URL(baseURL).origin, FIXTURES[pg.role]);
  if (pg.session) {
    await context.addInitScript(entries => {
      for (const [k, v] of Object.entries(entries)) sessionStorage.setItem(k, v);
    }, pg.session);
  }
  await context.addInitScript(installClsObserver);
  const page = await context.newPage();
  const pageErrors: string[] = [];
  page.on('pageerror', e => pageErrors.push(e.message));
  await page.goto(pg.path, { waitUntil: 'networkidle' });
  // let debounced fetches, chart animations and late layout shifts finish
  await page.waitForTimeout(1500);
  return { context, page, unmocked, pageErrors };
}

for (const pg of PAGES) {
  for (const vp of VIEWPORTS) {
    const name = `${slug(pg.path)}-${vp.width}`;
    test(`${pg.path.split('?')[0]} as ${pg.role} @${vp.width}`, async ({ browser, baseURL }) => {
      const { context, page, unmocked, pageErrors } = await load(browser, baseURL!, pg, vp);
      const finalPath = new URL(page.url()).pathname;

      const dom = await page.evaluate(measureDom);
      await page.addScriptTag({ path: AXE_SCRIPT });
      const axe: AxeViolation[] = await page.evaluate(async () => {
        const res = await (window as any).axe.run(document, { resultTypes: ['violations'] });
        return res.violations.map((v: any) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help }));
      });
      await page.screenshot({ path: path.join(SHOT_DIR, `${name}.png`), fullPage: true, animations: 'disabled' });
      await context.close();

      const clsLoads = [dom.cls];
      for (let i = 1; i < CLS_LOADS; i++) {
        const again = await load(browser, baseURL!, pg, vp);
        clsLoads.push(await again.page.evaluate(() => Math.round(((window as any).__cls || 0) * 10000) / 10000));
        await again.context.close();
      }
      const cls = [...clsLoads].sort((a, b) => a - b)[Math.floor(clsLoads.length / 2)];

      fs.mkdirSync(RAW_DIR, { recursive: true });
      fs.writeFileSync(path.join(RAW_DIR, `${name}.json`), JSON.stringify({
        path: pg.path, role: pg.role, note: pg.note || '', width: vp.width, finalPath,
        screenshot: `screenshots/${name}.png`, browserVersion: browser.version(), axe, ...dom, cls, clsLoads,
        unmocked, pageErrors,
      }, null, 2));

      expect(unmocked, 'API calls with no fixture route').toEqual([]);
      expect(finalPath, 'page redirected away: auth state or fixture is wrong').toBe(pg.expect ?? pg.path.split('?')[0]);
      expect(pageErrors, 'uncaught errors in the page').toEqual([]);
    });
  }
}
