import type { CSSProperties } from 'react';
import { cx } from './cx';

// Placeholder shapes while data loads. Size them like the content they stand for, so nothing moves when it
// arrives. The shapes are hidden from screen readers; pass `label` to announce the loading once (role="status").
export function Skeleton({ width = '100%', height = 16, radius, lines = 1, label, className }:
  { width?: CSSProperties['width']; height?: number; radius?: number; lines?: number; label?: string;
    className?: string }) {
  const shapes = Array.from({ length: lines }, (_, i) => (
    <span key={i} className={cx('ui-skeleton', className)} aria-hidden="true"
      // the last of several lines is shorter, like a paragraph
      style={{ width: lines > 1 && i === lines - 1 ? '60%' : width, height, borderRadius: radius }} />
  ));
  if (!label) return <>{shapes}</>;
  return (
    <div role="status" className="ui-skeleton-group">
      <span className="sr-only">{label}</span>
      {shapes}
    </div>
  );
}
