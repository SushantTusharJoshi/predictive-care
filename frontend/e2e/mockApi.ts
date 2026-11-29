import type { BrowserContext } from '@playwright/test';
import type { Fixture, Route } from './fixtures/types';

// Every request that leaves the app's own origin is treated as an API call and answered from the role's
// fixture, so no backend is needed and NEXT_PUBLIC_API_BASE can be anything. A call with no matching
// route gets a 404 and is recorded in `unmocked`; the audit fails when that list is not empty.
export const API_DELAY_MS = 300;

function matches(route: Route, method: string, path: string): boolean {
  if (route.method !== method) return false;
  const want = route.path.split('/');
  const got = path.split('/');
  return want.length === got.length && want.every((seg, i) => seg.startsWith(':') ? got[i] !== '' : seg === got[i]);
}

// `served` (optional) collects every answered call and its body, for the PHI checks in rbac.ts.
export async function mockApi(context: BrowserContext, appOrigin: string, fixture: Fixture,
  served: { path: string; body: unknown }[] = []) {
  const unmocked: string[] = [];
  const routes: Route[] = [
    ...(fixture.me ? [{ method: 'GET', path: '/auth/me', body: fixture.me }] : []),
    ...fixture.routes,
  ];

  await context.route('**/*', async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin === appOrigin || url.protocol === 'data:' || url.protocol === 'blob:') return route.continue();

    const cors = {
      'access-control-allow-origin': appOrigin,
      'access-control-allow-headers': 'Authorization, Content-Type',
      'access-control-allow-methods': 'GET, POST, PUT, DELETE, OPTIONS',
    };
    if (req.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });

    // a fixed latency, so data always lands after the first paint and layout shift is repeatable
    await new Promise(done => setTimeout(done, API_DELAY_MS));
    const hit = routes.find(r => matches(r, req.method(), url.pathname));
    if (!hit) {
      unmocked.push(`${req.method()} ${url.pathname}`);
      return route.fulfill({ status: 404, headers: cors, contentType: 'application/json', body: '{"detail":"not mocked"}' });
    }
    served.push({ path: url.pathname, body: hit.body });
    return route.fulfill({ status: hit.status ?? 200, headers: cors, contentType: 'application/json', body: JSON.stringify(hit.body) });
  });

  if (fixture.me) {
    const { role, name, demo } = fixture.me;
    // the same keys lib/api.ts login() writes after POST /auth/login
    await context.addInitScript(([r, n, d]) => {
      localStorage.setItem('token', 'e2e-synthetic-jwt');
      localStorage.setItem('role', r);
      localStorage.setItem('name', n);
      localStorage.setItem('demo', d);
    }, [role, name, String(demo)]);
  }

  return unmocked;
}
