'use client';
import { useEffect, useRef, useState } from 'react';

// CSS motion is switched off for reduced-motion viewers in app/globals.css. These hooks cover the motion that
// JavaScript drives (recharts' draw-in), which CSS cannot reach.

const QUERY = '(prefers-reduced-motion: reduce)';

export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(QUERY).matches;
}

export function useReducedMotion(): boolean {
  // false on the first render, as on the server, so hydration matches; the effect reads the real setting
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia(QUERY);
    const update = () => setReduced(mq.matches);
    update();
    mq.addEventListener?.('change', update);
    return () => mq.removeEventListener?.('change', update);
  }, []);
  return reduced;
}

const NONE: ReadonlySet<string> = new Set();

// The keys that were not in the list the last time it changed, for the one-time highlight of rows that just
// arrived (DataTable `isNew`, or the ui-arrive class on any item). Pass null while the list is still loading:
// nothing counts as new on the first load. Pass `reset` (a string or number, for example the current filters):
// when it changes, the next list counts as a first load again, so a new query never lights up every row.
export function useNewKeys(keys: readonly string[] | null, reset?: unknown): ReadonlySet<string> {
  const seen = useRef<Set<string> | null>(null);
  const last = useRef<{ signature: string | null; reset: unknown }>({ signature: null, reset });
  const [fresh, setFresh] = useState<ReadonlySet<string>>(NONE);
  const signature = keys ? keys.join('\u0000') : null;
  useEffect(() => {
    if (!keys) {
      seen.current = null;
      last.current = { signature: null, reset };
      setFresh(NONE);
      return;
    }
    const resetChanged = last.current.reset !== reset;
    const listChanged = last.current.signature !== signature;
    last.current = { signature, reset };
    if (resetChanged && !listChanged) {
      // the query changed but its rows have not loaded yet: wait for them
      seen.current = null;
      setFresh(NONE);
      return;
    }
    const prev = resetChanged ? null : seen.current;
    seen.current = new Set(keys);
    const added = prev ? keys.filter(k => !prev.has(k)) : [];
    setFresh(added.length ? new Set(added) : NONE);
  }, [signature, reset]);
  return fresh;
}

// The chart length matches --duration-slow (250 ms).
export const CHART_DRAW_MS = 250;

// Props for a recharts series: draw in once when the chart first appears, never again on later data updates,
// and not at all for reduced-motion viewers.
export function useChartDrawIn(): { isAnimationActive: boolean; animationDuration: number; animationEasing: 'ease-out' } {
  const reduced = useReducedMotion();
  const [firstRun, setFirstRun] = useState(true);
  useEffect(() => {
    const t = setTimeout(() => setFirstRun(false), CHART_DRAW_MS + 100);
    return () => clearTimeout(t);
  }, []);
  return { isAnimationActive: firstRun && !reduced, animationDuration: CHART_DRAW_MS, animationEasing: 'ease-out' };
}

// Colours for recharts, as CSS variables so a chart follows the theme without re-rendering.
export const CHART = {
  series: ['var(--color-chart-1)', 'var(--color-chart-2)', 'var(--color-chart-3)', 'var(--color-chart-4)'],
  grid: 'var(--color-chart-grid)',
  axis: 'var(--color-text-muted)',
  tick: { fill: 'var(--color-text-muted)', fontSize: 14 },
  tooltip: {
    contentStyle: {
      background: 'var(--color-surface)', border: '1px solid var(--color-border)', borderRadius: 8,
      color: 'var(--color-text)', fontSize: 14,
    },
    labelStyle: { color: 'var(--color-text)', fontWeight: 600 },
    itemStyle: { color: 'var(--color-text)' },
    cursor: { fill: 'var(--color-accent-subtle)' },
  },
} as const;
