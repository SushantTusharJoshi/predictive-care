'use client';
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { Icon } from './icons';
import { TONE_ICON, type Tone } from './Badge';
import { cx } from './cx';

type ToastTone = Exclude<Tone, 'neutral'>;
export type ToastInput = { tone?: ToastTone; title: ReactNode; description?: ReactNode; duration?: number };
type ToastItem = ToastInput & { id: number; leaving?: boolean };

// Confirmations stay 8 s, long enough to read slowly; errors stay until closed.
const DEFAULT_MS = 8000;
const LEAVE_MS = 200;

const ToastContext = createContext<{ show: (t: ToastInput) => number; dismiss: (id: number) => void } | null>(null);

// Wrap the app once (app/layout.tsx). Toasts are short confirmations of something the viewer just did; never
// put the only copy of important information in one. Danger toasts are announced at once (role="alert"),
// others politely. A toast pauses while hovered or focused.
export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const next = useRef(1);

  const remove = useCallback((id: number) => setItems(list => list.filter(t => t.id !== id)), []);
  const dismiss = useCallback((id: number) => {
    setItems(list => list.map(t => (t.id === id ? { ...t, leaving: true } : t)));
    setTimeout(() => remove(id), LEAVE_MS);
  }, [remove]);
  const show = useCallback((t: ToastInput) => {
    const id = next.current++;
    setItems(list => [...list, { tone: 'info', ...t, id }]);
    return id;
  }, []);

  return (
    <ToastContext.Provider value={{ show, dismiss }}>
      {children}
      <div className="ui-toasts" aria-live="polite" aria-relevant="additions">
        {items.map(t => <Toast key={t.id} item={t} onDismiss={() => dismiss(t.id)} />)}
      </div>
    </ToastContext.Provider>
  );
}

function Toast({ item, onDismiss }: { item: ToastItem; onDismiss: () => void }) {
  const [paused, setPaused] = useState(false);
  const tone = item.tone ?? 'info';
  const duration = item.duration ?? (tone === 'danger' ? 0 : DEFAULT_MS);
  useEffect(() => {
    if (!duration || paused || item.leaving) return;
    const t = setTimeout(onDismiss, duration);
    return () => clearTimeout(t);
  }, [duration, paused, item.leaving]);

  return (
    <div role={tone === 'danger' ? 'alert' : undefined}
      className={cx('ui-toast', `ui-toast--${tone}`, item.leaving && 'is-leaving')}
      onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)} onBlur={() => setPaused(false)}>
      <Icon name={TONE_ICON[tone]!} size={22} className="ui-toast__icon" />
      <div className="ui-toast__body">
        <p className="ui-toast__title">{item.title}</p>
        {item.description && <p className="ui-toast__description">{item.description}</p>}
      </div>
      <button type="button" className="ui-icon-button" onClick={onDismiss} aria-label="Dismiss notification">
        <Icon name="x" size={20} />
      </button>
    </div>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast needs a <ToastProvider> above it (app/layout.tsx has one)');
  return ctx;
}
