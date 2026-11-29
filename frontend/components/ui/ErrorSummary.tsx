'use client';
import { useEffect, useId, useRef, type MouseEvent } from 'react';
import { cx } from './cx';

// One problem found on submit. `field` is the id of the control to fix; leave it out for a problem that no
// field can fix (the server is down, too many tries).
export type FormError = { field?: string; message: string };

const PREFIX = 'Error: ';

// The message for one control, for its Field `error`.
export function errorFor(errors: FormError[], field: string): string | undefined {
  return errors.find(e => e.field === field)?.message;
}

// The list of problems at the top of a form after a failed submit. While it is shown the page title starts
// with "Error: ". It takes focus when it appears and again each time `focusKey` changes (count the failed
// submits), so a screen reader reads it and a keyboard user starts from it. Each item links to its field and
// moves focus there. Render it only when there are errors.
export function ErrorSummary({ errors, focusKey, title = 'There is a problem', className }:
  { errors: FormError[]; focusKey?: number; title?: string; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();

  useEffect(() => {
    if (!document.title.startsWith(PREFIX)) document.title = PREFIX + document.title;
    return () => {
      if (document.title.startsWith(PREFIX)) document.title = document.title.slice(PREFIX.length);
    };
  }, []);

  useEffect(() => { ref.current?.focus(); }, [focusKey]);

  function go(e: MouseEvent<HTMLAnchorElement>, field: string) {
    const target = document.getElementById(field);
    if (!target) return;
    e.preventDefault();
    target.focus();
    target.scrollIntoView?.({ block: 'center' });
  }

  return (
    <div ref={ref} tabIndex={-1} role="alert" aria-labelledby={titleId} className={cx('ui-error-summary', className)}>
      <h2 id={titleId} className="ui-error-summary__title">{title}</h2>
      <ul className="ui-error-summary__list">
        {errors.map((e, i) => (
          <li key={`${e.field ?? 'form'}-${i}`}>
            {e.field
              ? <a href={`#${e.field}`} onClick={ev => go(ev, e.field!)}>{e.message}</a>
              : e.message}
          </li>
        ))}
      </ul>
    </div>
  );
}
