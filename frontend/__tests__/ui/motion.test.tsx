import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { CHART_DRAW_MS, useChartDrawIn, useReducedMotion } from '../../components/ui';

// Reduced motion. jsdom applies no stylesheet media queries, so the CSS half is checked on the stylesheet text;
// the JavaScript half (recharts' draw-in) is checked by rendering with matchMedia reporting the preference.

const globals = readFileSync(resolve(__dirname, '../../app/globals.css'), 'utf8');
const ui = readFileSync(resolve(__dirname, '../../components/ui/ui.css'), 'utf8');

function reducedBlocks(css: string): string {
  const out: string[] = [];
  const re = /@media \(prefers-reduced-motion: reduce\) \{/g;
  for (let m = re.exec(css); m; m = re.exec(css)) {
    let depth = 1;
    let i = m.index + m[0].length;
    for (; i < css.length && depth > 0; i++) {
      if (css[i] === '{') depth++;
      else if (css[i] === '}') depth--;
    }
    out.push(css.slice(m.index, i));
  }
  return out.join('\n');
}

function stubMatchMedia(reduce: boolean) {
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: q.includes('prefers-reduced-motion') ? reduce : false, media: q,
    addEventListener: () => {}, removeEventListener: () => {},
  }));
}

afterEach(() => vi.useRealTimers());

describe('reduced motion in CSS', () => {
  const block = reducedBlocks(globals);

  it('zeroes every motion duration token', () => {
    const tokens = Array.from(globals.matchAll(/^\s*(--duration-[a-z]+):/gm), m => m[1]);
    expect(tokens.length).toBeGreaterThanOrEqual(5);
    for (const t of new Set(tokens)) expect(block).toMatch(new RegExp(`${t}:\\s*0ms`));
  });

  it('cuts every animation and transition short and stops loops', () => {
    expect(block).toMatch(/animation-duration:\s*0\.01ms !important/);
    expect(block).toMatch(/animation-iteration-count:\s*1 !important/);
    expect(block).toMatch(/transition-duration:\s*0\.01ms !important/);
  });

  it('switches off every animated component class by name', () => {
    const uiBlock = reducedBlocks(ui);
    // every rule in ui.css that starts an animation, other than the reduced-motion rule itself
    const animated = new Set<string>();
    for (const m of ui.matchAll(/([^{}]+)\{[^}]*\banimation:\s*(?!none)[^;]*;/g)) {
      for (const sel of m[1].split(',')) {
        // the animated element is the last class in the selector
        const classes = Array.from(sel.matchAll(/\.(ui-[a-z_-]+)/g), c => c[1]);
        if (classes.length) animated.add(classes[classes.length - 1]);
      }
    }
    expect(animated.size).toBeGreaterThan(4);
    for (const cls of animated) {
      expect(uiBlock, `.${cls} is animated but not listed under prefers-reduced-motion`).toContain(`.${cls}`);
    }
  });

  it('pins the table header row', () => {
    expect(ui).toMatch(/\.ui-table th \{[^}]*position: sticky;[^}]*top: 0;/);
  });
});

describe('reduced motion in JavaScript', () => {
  it('reports the preference', () => {
    stubMatchMedia(true);
    expect(renderHook(() => useReducedMotion()).result.current).toBe(true);
    stubMatchMedia(false);
    expect(renderHook(() => useReducedMotion()).result.current).toBe(false);
  });

  it('turns the chart draw-in off', () => {
    stubMatchMedia(true);
    expect(renderHook(() => useChartDrawIn()).result.current.isAnimationActive).toBe(false);
  });

  it('otherwise draws a chart in once, then never again on later updates', () => {
    vi.useFakeTimers();
    stubMatchMedia(false);
    const { result, rerender } = renderHook(() => useChartDrawIn());
    expect(result.current).toEqual({ isAnimationActive: true, animationDuration: CHART_DRAW_MS, animationEasing: 'ease-out' });
    act(() => { vi.advanceTimersByTime(CHART_DRAW_MS + 100); });
    rerender();
    expect(result.current.isAnimationActive).toBe(false);
  });

  it('keeps transitions inside 150 to 250 ms', () => {
    const root = globals.slice(globals.indexOf(':root {'), globals.indexOf('}', globals.indexOf(':root {')));
    for (const t of ['fast', 'base', 'slow']) {
      const ms = Number(root.match(new RegExp(`--duration-${t}:\\s*(\\d+)ms`))![1]);
      expect(ms).toBeGreaterThanOrEqual(150);
      expect(ms).toBeLessThanOrEqual(250);
    }
    expect(CHART_DRAW_MS).toBeLessThanOrEqual(250);
  });
});
