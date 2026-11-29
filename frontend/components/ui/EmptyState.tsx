import type { ReactNode } from 'react';
import { Icon, type IconName } from './icons';

// What a list or table shows when it has nothing yet: a plain sentence, optionally why and what to do next.
export function EmptyState({ title, description, icon = 'inbox', action }:
  { title: ReactNode; description?: ReactNode; icon?: IconName; action?: ReactNode }) {
  return (
    <div className="ui-empty">
      <Icon name={icon} size={28} className="ui-empty__icon" />
      <p className="ui-empty__title">{title}</p>
      {description && <p className="ui-empty__description">{description}</p>}
      {action && <div className="ui-empty__action">{action}</div>}
    </div>
  );
}
