'use client';
import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { cx } from './cx';

export type TabItem = { id: string; label: ReactNode; content: ReactNode };

// WAI-ARIA tabs: one tab stop for the list, arrow keys (and Home, End) move and select, the panel fades in.
// Controlled with `value` and `onChange`, or uncontrolled from `defaultValue` (the first tab otherwise).
export function Tabs({ label, items, value, defaultValue, onChange }:
  { label: string; items: TabItem[]; value?: string; defaultValue?: string; onChange?: (id: string) => void }) {
  const base = useId();
  const [inner, setInner] = useState(defaultValue ?? items[0]?.id);
  const active = value ?? inner;
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});

  function select(id: string, focus = false) {
    if (value === undefined) setInner(id);
    onChange?.(id);
    if (focus) refs.current[id]?.focus();
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const i = items.findIndex(t => t.id === active);
    const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: items.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    select(items[(next + items.length) % items.length].id, true);
  }

  const current = items.find(t => t.id === active) ?? items[0];
  return (
    <div className="ui-tabs">
      <div role="tablist" aria-label={label} className="ui-tabs__list" onKeyDown={onKeyDown}>
        {items.map(t => {
          const selected = t.id === current?.id;
          return (
            <button key={t.id} ref={el => { refs.current[t.id] = el; }} type="button" role="tab"
              id={`${base}-tab-${t.id}`} aria-selected={selected} aria-controls={`${base}-panel-${t.id}`}
              tabIndex={selected ? 0 : -1} className={cx('ui-tabs__tab', selected && 'is-selected')}
              onClick={() => select(t.id)}>
              {t.label}
            </button>
          );
        })}
      </div>
      {items.map(t => (
        // every panel stays in the DOM so aria-controls always resolves; showing a hidden panel restarts its
        // fade-in animation
        <div key={t.id} role="tabpanel" id={`${base}-panel-${t.id}`} aria-labelledby={`${base}-tab-${t.id}`}
          tabIndex={0} hidden={t.id !== current?.id} className="ui-tabs__panel ui-anim-enter">
          {t.content}
        </div>
      ))}
    </div>
  );
}
