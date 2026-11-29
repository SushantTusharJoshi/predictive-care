import type { ReactNode } from 'react';

// The top of a page: one h1, an optional line of context and optional actions. Use once per page.
export function PageHeader({ title, description, actions }:
  { title: ReactNode; description?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="ui-page-header">
      <div className="ui-page-header__text">
        <h1 className="ui-page-header__title">{title}</h1>
        {description && <p className="ui-page-header__description">{description}</p>}
      </div>
      {actions && <div className="ui-page-header__actions">{actions}</div>}
    </header>
  );
}
