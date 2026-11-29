import type { ReactNode } from 'react';
import { Icon } from './icons';
import { TONE_ICON, type Tone } from './Badge';
import { cx } from './cx';

type AlertTone = Exclude<Tone, 'neutral'>;

// A message about the page or a task: icon, optional title, text and an optional action. Danger alerts are
// announced at once (role="alert"); the others politely (role="status"). Pass role={null} for a static note
// that should not be announced.
export function Alert({ tone = 'info', title, children, action, role, className }:
  { tone?: AlertTone; title?: ReactNode; children?: ReactNode; action?: ReactNode;
    role?: 'alert' | 'status' | null; className?: string }) {
  const resolved = role === undefined ? (tone === 'danger' ? 'alert' : 'status') : role ?? undefined;
  return (
    <div className={cx('ui-alert', `ui-alert--${tone}`, className)} role={resolved}>
      <Icon name={TONE_ICON[tone]!} size={22} className="ui-alert__icon" />
      <div className="ui-alert__body">
        {title && <p className="ui-alert__title">{title}</p>}
        {children && <div className="ui-alert__text">{children}</div>}
      </div>
      {action && <div className="ui-alert__action">{action}</div>}
    </div>
  );
}
