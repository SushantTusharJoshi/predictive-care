import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { checkContrast, contrast } from '../../scripts/check-contrast.mjs';

// Runs scripts/check-contrast.mjs over app/globals.css: every text pair must reach 4.5:1 and every UI or chart
// pair 3:1, in the light and the dark theme. The same check runs standalone: node scripts/check-contrast.mjs

const css = readFileSync(resolve(__dirname, '../../app/globals.css'), 'utf8');

describe('colour token contrast (WCAG AA)', () => {
  it('computes WCAG ratios correctly', () => {
    expect(contrast('#000000', '#ffffff')).toBeCloseTo(21, 5);
    expect(contrast('#ffffff', '#ffffff')).toBeCloseTo(1, 5);
    expect(contrast('#767676', '#ffffff')).toBeCloseTo(4.54, 2);
  });

  it('every pair in both themes meets its floor', () => {
    const { rows, problems } = checkContrast(css);
    expect(problems).toEqual([]);
    expect(rows.filter((r: any) => r.theme === 'light').length).toBe(rows.filter((r: any) => r.theme === 'dark').length);
    expect(rows.length).toBeGreaterThan(100);
  });

  it('fails a pair that is under AA (negative control)', () => {
    const broken = css.replace(/--color-text-muted: #[0-9a-f]+;/, '--color-text-muted: #9ca3af;');
    const { problems } = checkContrast(broken);
    expect(problems.some((p: string) => p.startsWith('light: text-muted on'))).toBe(true);
  });

  it('fails when a theme is missing a token', () => {
    const broken = css.replace(/(:root\[data-theme='dark'\] \{[^}]*?)--color-warning: #[0-9a-f]+;/, '$1');
    expect(checkContrast(broken).problems).toContain('dark: --color-warning is not defined');
  });
});
