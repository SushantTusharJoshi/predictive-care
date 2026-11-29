#!/usr/bin/env node
// WCAG 2.2 AA contrast check for the colour tokens in app/globals.css, in both themes.
// Reads the light block (`:root {`) and the dark block (`:root[data-theme='dark'] {`), so the check can never
// drift from the stylesheet. Exits 1 when any pair is under its AA floor or a theme is missing a token.
//
//   node scripts/check-contrast.mjs          prints every pair and its ratio
//
// Floors: 4.5:1 for text (WCAG 1.4.3), 3:1 for UI parts and graphics such as input borders, the focus ring and
// chart marks (WCAG 1.4.11). Which pairs are checked is listed in PAIRS below; docs/ui/design-system.md explains
// which token goes on which background.

import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const TEXT = 4.5;
const UI = 3;

const NEUTRAL_BG = ['bg', 'surface', 'surface-sunken'];
const STATUS = ['success', 'warning', 'danger', 'info'];

// [foreground token, background token, floor, why]
function pairs() {
  const out = [];
  // Every text token on every neutral background.
  const neutralText = ['text', 'text-secondary', 'text-muted', 'accent', ...STATUS];
  for (const fg of neutralText) for (const bg of NEUTRAL_BG) out.push([fg, bg, TEXT, 'text on page or card']);
  // Text on the accent tint (active nav item, selected tab, highlighted row).
  for (const fg of ['text', 'text-secondary', 'text-muted', 'accent']) out.push([fg, 'accent-subtle', TEXT, 'text on accent tint']);
  // Status tints: their own text colour, and body text (Alert body) on each tint.
  for (const s of STATUS) {
    out.push([`${s}-on-subtle`, `${s}-subtle`, TEXT, 'badge or alert text on its tint']);
    out.push(['text', `${s}-subtle`, TEXT, 'alert body text on its tint']);
  }
  // Filled buttons, resting and hovered.
  for (const bg of ['accent-solid', 'accent-solid-hover']) out.push(['on-accent', bg, TEXT, 'primary button label']);
  for (const bg of ['danger-solid', 'danger-solid-hover']) out.push(['on-danger', bg, TEXT, 'danger button label']);
  // UI parts and graphics on every neutral background.
  for (const fg of ['border-strong', 'focus', 'accent-solid', 'chart-1', 'chart-2', 'chart-3', 'chart-4']) {
    for (const bg of NEUTRAL_BG) out.push([fg, bg, UI, 'UI part or chart mark']);
  }
  return out;
}

function hexToRgb(hex) {
  let h = hex.trim().replace('#', '');
  if (h.length === 3) h = h.split('').map(c => c + c).join('');
  if (!/^[0-9a-fA-F]{6}$/.test(h)) throw new Error(`not a #rgb or #rrggbb colour: ${hex}`);
  return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
}

function luminance(hex) {
  const [r, g, b] = hexToRgb(hex).map(c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrast(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

// `--color-<name>: <value>;` declarations inside the first block that starts with `selector {`.
export function readTokens(css, selector) {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`block not found: ${selector}`);
  const body = css.slice(start, css.indexOf('}', start));
  const tokens = {};
  for (const m of body.matchAll(/--color-([a-z0-9-]+):\s*([^;]+);/g)) tokens[m[1]] = m[2].trim();
  return tokens;
}

export function checkContrast(css) {
  const themes = {
    light: readTokens(css, ':root'),
    dark: readTokens(css, ":root[data-theme='dark']"),
  };
  const rows = [];
  const problems = [];
  const names = new Set([...Object.keys(themes.light), ...Object.keys(themes.dark)]);
  for (const [theme, tokens] of Object.entries(themes)) {
    for (const n of names) if (!(n in tokens)) problems.push(`${theme}: --color-${n} is not defined`);
    for (const [fg, bg, floor, why] of pairs()) {
      if (!(fg in tokens) || !(bg in tokens)) {
        problems.push(`${theme}: pair ${fg} on ${bg} uses an undefined token`);
        continue;
      }
      const ratio = contrast(tokens[fg], tokens[bg]);
      const pass = ratio >= floor;
      rows.push({ theme, fg, bg, ratio, floor, why, pass });
      if (!pass) problems.push(`${theme}: ${fg} on ${bg} is ${ratio.toFixed(2)}:1, under ${floor}:1 (${why})`);
    }
  }
  return { rows, problems };
}

const isMain = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const here = dirname(fileURLToPath(import.meta.url));
  const css = readFileSync(resolve(here, '../app/globals.css'), 'utf8');
  const { rows, problems } = checkContrast(css);
  for (const r of rows) {
    console.log(`${r.pass ? 'pass' : 'FAIL'}  ${r.theme.padEnd(5)}  ${r.ratio.toFixed(2).padStart(5)}:1 >= ${r.floor}  ${r.fg} on ${r.bg}`);
  }
  const min = theme => Math.min(...rows.filter(r => r.theme === theme && r.floor === TEXT).map(r => r.ratio));
  const minUi = theme => Math.min(...rows.filter(r => r.theme === theme && r.floor === UI).map(r => r.ratio));
  console.log(`\n${rows.length} pairs checked. Lowest text ratio: light ${min('light').toFixed(2)}, dark ${min('dark').toFixed(2)}. `
    + `Lowest UI ratio: light ${minUi('light').toFixed(2)}, dark ${minUi('dark').toFixed(2)}.`);
  if (problems.length) {
    console.error(`\n${problems.length} problem(s):\n${problems.join('\n')}`);
    process.exit(1);
  }
  console.log('All pairs meet WCAG AA.');
}
