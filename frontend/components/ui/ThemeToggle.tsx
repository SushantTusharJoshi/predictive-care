'use client';
import { useEffect, useState } from 'react';
import { applyTheme, currentTheme, saveTheme, storedTheme, type Theme } from '../../lib/theme';
import { Icon } from './icons';

// Switches between the light and dark theme and remembers the choice for this browser. Until the viewer
// chooses, the page follows the system setting, live.
export function ThemeToggle({ compact = false }: { compact?: boolean }) {
  const [theme, setTheme] = useState<Theme>('light');

  useEffect(() => {
    setTheme(currentTheme());
    if (typeof window.matchMedia !== 'function') return;
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const follow = () => {
      if (storedTheme()) return;
      const t: Theme = mq.matches ? 'dark' : 'light';
      applyTheme(t);
      setTheme(t);
    };
    mq.addEventListener?.('change', follow);
    return () => mq.removeEventListener?.('change', follow);
  }, []);

  const dark = theme === 'dark';
  function toggle() {
    const t: Theme = dark ? 'light' : 'dark';
    saveTheme(t);
    setTheme(t);
  }

  return (
    <button type="button" className="ui-button ui-button--ghost ui-theme-toggle" aria-pressed={dark} onClick={toggle}>
      <Icon name={dark ? 'moon' : 'sun'} size={20} />
      <span className={compact ? 'sr-only' : undefined}>Dark theme</span>
    </button>
  );
}
