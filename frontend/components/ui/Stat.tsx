import type { ReactNode } from 'react';
import { cx } from './cx';

// Key figures as a definition list: label above a large value, as many per row as fit. A figure that carries
// a status shows it as words (pass a Badge or RiskBadge to `status`), never by colouring the value.
export function StatGroup({ label, children, className }: { label?: string; children: ReactNode; className?: string }) {
  return <dl className={cx('ui-stats', className)} aria-label={label}>{children}</dl>;
}

export function Stat({ label, value, detail, status }:
  { label: ReactNode; value: ReactNode; detail?: ReactNode; status?: ReactNode }) {
  return (
    <div className="ui-stat">
      <dt className="ui-stat__label">{label}</dt>
      <dd className="ui-stat__value">{value ?? '-'}</dd>
      {status && <dd className="ui-stat__status">{status}</dd>}
      {detail && <dd className="ui-stat__detail">{detail}</dd>}
    </div>
  );
}
