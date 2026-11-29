import { defineConfig } from '@playwright/test';

// UI audit (not part of CI). By default it builds the app and serves the production build on port 3100;
// set E2E_BASE_URL to audit a server you already started instead. The API is never contacted: every
// call is answered from e2e/fixtures/ (see mockApi.ts), so no backend is needed. A server already on the port is
// never reused (it may be another checkout's code): the run stops instead. Give each checkout its own E2E_PORT.
const PORT = Number(process.env.E2E_PORT) || 3100;
const external = process.env.E2E_BASE_URL;

export default defineConfig({
  testDir: '.',
  testMatch: 'audit.spec.ts',
  outputDir: './.output/test-results',
  globalSetup: './setup.ts',
  globalTeardown: './report.ts',
  fullyParallel: true,
  workers: 4,
  retries: 0,
  timeout: 60_000,
  reporter: [['list']],
  use: {
    browserName: 'chromium',
    baseURL: external || `http://127.0.0.1:${PORT}`,
    headless: true,
    launchOptions: { args: ['--mute-audio'] },
  },
  webServer: external ? undefined : {
    command: `npx next build && npx next start -H 127.0.0.1 -p ${PORT}`,
    cwd: '..',
    url: `http://127.0.0.1:${PORT}`,
    reuseExistingServer: false,
    timeout: 300_000,
    env: { NEXT_TELEMETRY_DISABLED: '1' },
  },
});
