import path from 'node:path';

// Where a run writes: E2E_OUT (relative to frontend/) or e2e/.output, which git ignores.
// npm run e2e:baseline points it at docs/ui/baseline-2026-11-29.
export const FRONTEND_DIR = path.resolve(__dirname, '..');
export const OUT_DIR = path.resolve(FRONTEND_DIR, process.env.E2E_OUT || 'e2e/.output');
export const SHOT_DIR = path.join(OUT_DIR, 'screenshots');
export const RAW_DIR = path.join(OUT_DIR, 'raw');
// C6 denied-route visits, merged into the page results by report.ts
export const DENIED_DIR = path.join(RAW_DIR, 'denied');
