import { createRequire } from 'node:module';
import { afterEach, describe, expect, it } from 'vitest';

// Security review 2026-11-29, L-8: every page gets a Content-Security-Policy with frame-ancestors 'none' and
// X-Frame-Options: DENY (next.config.js headers()).
const require = createRequire(import.meta.url);
const CONFIG = require.resolve('../next.config.js');
const saved = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_API_BASE: process.env.NEXT_PUBLIC_API_BASE };

async function headersFor(env: Record<string, string>) {
  Object.assign(process.env, env);
  delete require.cache[CONFIG];
  const config = require(CONFIG);
  const rules = await config.headers();
  expect(rules).toHaveLength(1);
  expect(rules[0].source).toBe('/:path*');
  return Object.fromEntries(rules[0].headers.map((h: { key: string; value: string }) => [h.key, h.value]));
}

afterEach(() => {
  Object.assign(process.env, saved);
  delete require.cache[CONFIG];
});

describe('security headers', () => {
  it('production pages refuse framing and only talk to their own origin and the API', async () => {
    const headers = await headersFor({ NODE_ENV: 'production', NEXT_PUBLIC_API_BASE: 'https://api.example.test/v1' });
    const csp: string = headers['Content-Security-Policy'];
    const directives = Object.fromEntries(csp.split('; ').map((d) => [d.split(' ')[0], d.slice(d.indexOf(' ') + 1)]));
    expect(directives['frame-ancestors']).toBe("'none'");
    expect(directives['connect-src']).toBe("'self' https://api.example.test");
    expect(directives['script-src']).toBe("'self' 'unsafe-inline'");
    expect(directives['object-src']).toBe("'none'");
    expect(directives['default-src']).toBe("'self'");
    expect(headers['X-Frame-Options']).toBe('DENY');
    expect(headers['X-Content-Type-Options']).toBe('nosniff');
    expect(headers['Referrer-Policy']).toBe('no-referrer');
  });
});
