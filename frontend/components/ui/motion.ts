'use client';
import { useEffect, useState } from 'react';

// CSS motion is switched off for reduced-motion viewers in app/globals.css. These hooks cover the motion that
// JavaScript drives (recharts' draw-in), which CSS cannot reach.

const QUERY = '(prefers-reduced-motion: reduce)';

export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(QUERY).matches;
}

export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(prefersReducedMotion);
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
