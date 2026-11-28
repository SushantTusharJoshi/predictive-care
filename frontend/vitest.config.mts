import { defineConfig } from 'vitest/config';

// Frontend unit and accessibility tests (PC-F8, PC-N7). jsdom stands in for the browser;
// Vite's built-in Oxc transform compiles the TSX with the automatic React runtime (tsconfig keeps
// jsx: preserve for Next), so no Vite React plugin is needed.
export default defineConfig({
  oxc: { jsx: { runtime: 'automatic' } },
  test: {
    environment: 'jsdom',
    include: ['__tests__/**/*.test.{ts,tsx}'],
    setupFiles: ['./vitest.setup.ts'],
    restoreMocks: true,
  },
});
