import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { vi } from 'vitest';
import type { Me } from '../../lib/roles';

// ROLE_PERMISSIONS read straight from backend/app/services/auth.py, so the nav tests follow the server's table
// instead of a copy that could drift.
export function rolePermissions(): Record<string, string[]> {
  const src = readFileSync(resolve(__dirname, '../../../backend/app/services/auth.py'), 'utf8');
  const start = src.indexOf('ROLE_PERMISSIONS = {');
  const block = src.slice(start, src.indexOf('\n}\n', start));
  const out: Record<string, string[]> = {};
  for (const m of block.matchAll(/"(\w+)":\s*\[([^\]]*)\]/g)) {
    out[m[1]] = Array.from(m[2].matchAll(/"(\w+)"/g), x => x[1]);
  }
  return out;
}

export function meFor(role: string, username = role): Me {
  return {
    username, role, name: `Demo ${role}`, demo: true,
    permissions: rolePermissions()[role] || [],
    visibility: { scope: 'x', view: 'x', field_groups: [], deidentified: role === 'admin' },
  };
}

export type Routes = Record<string, unknown | ((init?: RequestInit) => unknown)>;

// fetch stub: answers by path (no query string); unknown paths get 404. Returns the mock for call inspection.
export function stubFetch(routes: Routes) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    if (!(path in routes)) return new Response('not found', { status: 404 });
    const value = routes[path];
    const body = typeof value === 'function' ? (value as (i?: RequestInit) => unknown)(init) : value;
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

export function calls(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls.map(([input, init]) => ({
    path: new URL(String(input)).pathname,
    method: (init?.method || 'GET').toUpperCase(),
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  }));
}

export function signIn(role: string) {
  localStorage.setItem('token', 'test-token');
  localStorage.setItem('role', role);
}

// recharts' ResponsiveContainer needs ResizeObserver, which jsdom does not have
export function stubResizeObserver() {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
}
