import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { axe } from 'jest-axe';
import axeCore from 'axe-core';
import LoginPage from '../app/page';

// PC-N7: automated accessibility floor for the login page (see docs/ux-audit-2026-11-28.md).

const FOCUSABLE = 'a[href], button, input, select, textarea, [tabindex]';

function renderLogin() {
  document.documentElement.lang = 'en';
  document.title = 'PredictiveCare';
  return render(<LoginPage />);
}

describe('login page sign-up link', () => {
  it('links new patients to /signup', () => {
    renderLogin();
    expect(screen.getByRole('link', { name: 'New patient? Sign up' }).getAttribute('href')).toBe('/signup');
  });
});

describe('login page accessibility (PC-N7)', () => {
  it('has no serious or critical axe violations', async () => {
    const { container } = renderLogin();
    const results = await axe(container);
    const blocking = results.violations.filter(v => v.impact === 'serious' || v.impact === 'critical');

    // Logged so the CI output records every finding, including the minor ones.
    console.info(`axe-core ${axeCore.version}: ${results.passes.length} rules passed, `
      + `${results.violations.length} violations `
      + `(${results.violations.map(v => `${v.id}:${v.impact}`).join(', ') || 'none'}), `
      + `${results.incomplete.length} need review `
      + `(${results.incomplete.map(v => v.id).join(', ') || 'none'})`);

    expect(blocking.map(v => `${v.id}: ${v.help}`)).toEqual([]);
  });

  it('gives every input a label', () => {
    const { container } = renderLogin();
    const inputs = Array.from(container.querySelectorAll('input'));
    expect(inputs.length).toBeGreaterThan(0);
    for (const input of inputs) {
      const labelled = (input.labels?.length ?? 0) > 0
        || !!input.getAttribute('aria-label') || !!input.getAttribute('aria-labelledby');
      expect(labelled, `input #${input.id || input.name} has no label`).toBe(true);
    }
    expect(screen.getByLabelText('Username')).toBeTruthy();
    expect(screen.getByLabelText('Password')).toBeTruthy();
  });

  it('has focusable controls for the whole sign-in flow', () => {
    const { container } = renderLogin();
    const focusable = Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE))
      .filter(el => el.tabIndex >= 0 && !(el as HTMLButtonElement).disabled);
    expect(focusable.length).toBeGreaterThanOrEqual(3);

    for (const el of [screen.getByLabelText('Username'), screen.getByLabelText('Password'),
      screen.getByRole('button', { name: 'Sign In' })]) {
      expect(focusable).toContain(el);
      el.focus();
      expect(document.activeElement).toBe(el);
    }
  });
});
