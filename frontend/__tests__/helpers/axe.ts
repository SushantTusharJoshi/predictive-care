import { expect } from 'vitest';
import { axe } from 'jest-axe';

// Fails on any axe violation, at any impact. jsdom computes no layout, so colour contrast is checked separately
// by scripts/check-contrast.mjs (__tests__/ui/contrast.test.ts).
export async function expectNoAxeViolations(root: Element) {
  const results = await axe(root);
  expect(results.violations.map(v => `${v.id} (${v.impact}): ${v.help} at ${v.nodes.map(n => n.target.join(' ')).join(', ')}`)).toEqual([]);
}
