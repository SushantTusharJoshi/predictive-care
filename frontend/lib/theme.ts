// Light or dark theme, per viewer. Light is the default; a viewer who has not chosen follows the system setting
// (prefers-color-scheme). The choice is kept in a cookie, not localStorage, because sign-out clears
// localStorage and the theme should outlive a session. It holds only "light" or "dark".

export type Theme = 'light' | 'dark';

export const THEME_COOKIE = 'pc-theme';
const MAX_AGE = 60 * 60 * 24 * 365;

export function storedTheme(): Theme | null {
  if (typeof document === 'undefined') return null;
  const m = document.cookie.match(/(?:^|;\s*)pc-theme=(light|dark)(?:;|$)/);
  return m ? (m[1] as Theme) : null;
}

export function systemTheme(): Theme {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'light';
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function currentTheme(): Theme {
  return storedTheme() ?? systemTheme();
}

export function applyTheme(theme: Theme) {
  document.documentElement.setAttribute('data-theme', theme);
}

export function saveTheme(theme: Theme) {
  document.cookie = `${THEME_COOKIE}=${theme}; path=/; max-age=${MAX_AGE}; SameSite=Lax`;
  applyTheme(theme);
}

// Runs in <head> before first paint (app/layout.tsx), so a dark-theme viewer never sees a light flash.
// Mirrors currentTheme() above; keep the two in step.
export const THEME_INIT_SCRIPT = `(function(){var t='light';try{var m=document.cookie.match(/(?:^|;\\s*)pc-theme=(light|dark)(?:;|$)/);`
  + `if(m){t=m[1]}else if(window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches){t='dark'}}catch(e){}`
  + `document.documentElement.setAttribute('data-theme',t)})()`;
