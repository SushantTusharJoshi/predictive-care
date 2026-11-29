import type { CSSProperties, ReactNode } from 'react';
import { cx } from './cx';

// Layout primitives, so pages never hand-write flex or grid styles. Gaps are spacing tokens (--space-N).
export type Space = 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 | 12;

type Common = { gap?: Space; className?: string; children: ReactNode; as?: 'div' | 'section' | 'ul' | 'ol' };

function gapStyle(gap: Space | undefined): CSSProperties | undefined {
  return gap ? { gap: `var(--space-${gap})` } : undefined;
}

// Children one under another (default gap 16 px).
export function Stack({ gap, as: Tag = 'div', className, children }: Common) {
  return <Tag className={cx('ui-stack', className)} style={gapStyle(gap)}>{children}</Tag>;
}

// Children in a row that wraps on narrow screens (default gap 8 px): buttons, badges, filters.
export function Cluster({ gap, justify = 'start', as: Tag = 'div', className, children }:
  Common & { justify?: 'start' | 'between' | 'end' }) {
  return (
    <Tag className={cx('ui-cluster', justify !== 'start' && `ui-cluster--${justify}`, className)} style={gapStyle(gap)}>
      {children}
    </Tag>
  );
}

// Equal columns, as many as fit at `min` width each, one column on a phone (default gap 16 px).
// sm 160 px (figures), md 240 px (cards), lg 320 px (wide cards).
export function Grid({ gap, min = 'md', as: Tag = 'div', className, children }: Common & { min?: 'sm' | 'md' | 'lg' }) {
  return <Tag className={cx('ui-grid', `ui-grid--${min}`, className)} style={gapStyle(gap)}>{children}</Tag>;
}

// Filters above a list or table: labelled controls side by side, bottom-aligned, one per row on a phone.
// The group is named by `label` for screen readers.
export function FilterBar({ label, children, className }: { label: string; children: ReactNode; className?: string }) {
  return <div role="group" aria-label={label} className={cx('ui-filter-bar', className)}>{children}</div>;
}
