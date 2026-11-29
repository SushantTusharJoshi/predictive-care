import type { ReactNode } from 'react';
import { cx } from './cx';

// The page's <main>: centred, 1200 px wide (720 px for forms and reading), with 16, 24 or 32 px side gutters at
// phone, tablet and desktop widths. id="main" is the target of the skip link in Nav.
export function PageContainer({ width = 'default', className, children }:
  { width?: 'default' | 'narrow'; className?: string; children: ReactNode }) {
  return (
    <main id="main" tabIndex={-1} className={cx('ui-container', width === 'narrow' && 'ui-container--narrow', className)}>
      {children}
    </main>
  );
}
