import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { ThemeToggle } from '../../components/ui';
import { THEME_INIT_SCRIPT, currentTheme, storedTheme } from '../../lib/theme';

// Light by default; the system setting when the viewer has not chosen; the viewer's choice, kept in a cookie,
// otherwise. The inline <head> script and lib/theme.ts must agree.

function clearTheme() {
  document.cookie = 'pc-theme=; path=/; max-age=0';
  document.documentElement.removeAttribute('data-theme');
}

function stubSystem(dark: boolean) {
  const listeners: (() => void)[] = [];
  const mq = {
    matches: dark, media: '(prefers-color-scheme: dark)',
    addEventListener: (_: string, cb: () => void) => listeners.push(cb), removeEventListener: () => {},
  };
  vi.stubGlobal('matchMedia', (q: string) => (q.includes('prefers-color-scheme') ? mq : { ...mq, matches: false }));
  return { setDark(v: boolean) { mq.matches = v; listeners.forEach(cb => cb()); } };
}

function runInitScript() {
  // eslint-disable-next-line no-new-func
  new Function(THEME_INIT_SCRIPT)();
  return document.documentElement.getAttribute('data-theme');
}

afterEach(clearTheme);

describe('theme', () => {
  it('is light with no choice and no system preference (or no matchMedia)', () => {
    expect(currentTheme()).toBe('light');
    expect(runInitScript()).toBe('light');
  });

  it('follows a dark system setting until the viewer chooses', () => {
    stubSystem(true);
    expect(currentTheme()).toBe('dark');
    expect(runInitScript()).toBe('dark');
  });

  it("a stored choice wins over the system setting, in the script and the library", () => {
    stubSystem(true);
    document.cookie = 'pc-theme=light; path=/';
    expect(storedTheme()).toBe('light');
    expect(runInitScript()).toBe('light');
    document.cookie = 'pc-theme=dark; path=/';
    stubSystem(false);
    expect(runInitScript()).toBe('dark');
  });

  it('the toggle switches theme, sets data-theme and remembers the choice', async () => {
    render(<ThemeToggle />);
    const button = screen.getByRole('button', { name: 'Dark theme' });
    await act(async () => {});
    expect(button.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(button);
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(storedTheme()).toBe('dark');

    fireEvent.click(button);
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(storedTheme()).toBe('light');
  });

  it('survives sign-out, which clears localStorage', () => {
    document.cookie = 'pc-theme=dark; path=/';
    localStorage.clear();
    expect(runInitScript()).toBe('dark');
  });

  it('tracks live system changes only while the viewer has not chosen', async () => {
    const system = stubSystem(false);
    render(<ThemeToggle />);
    await act(async () => {});
    act(() => system.setDark(true));
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(screen.getByRole('button', { name: 'Dark theme' }).getAttribute('aria-pressed')).toBe('true');

    fireEvent.click(screen.getByRole('button', { name: 'Dark theme' })); // chooses light
    act(() => system.setDark(true));
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });
});
