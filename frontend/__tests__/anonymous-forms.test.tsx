import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import LoginPage from '../app/page';
import SignupPage from '../app/signup/page';
import CompletePage from '../app/signup/complete/page';
import ResetPasswordRequestPage from '../app/reset-password/page';
import { ResetPasswordConfirm } from '../app/reset-password/confirm/ConfirmForm';
import { AcceptInviteForm } from '../app/invite/accept/AcceptForm';
import { TOKEN_KEY } from '../app/signup/shared';
import { expectNoAxeViolations } from './helpers/axe';
import { metadata as rootMeta } from '../app/page';
import { metadata as signupMeta } from '../app/signup/layout';
import { metadata as verifyMeta } from '../app/signup/verify/layout';
import { metadata as completeMeta } from '../app/signup/complete/layout';
import { metadata as resetMeta } from '../app/reset-password/layout';
import { metadata as confirmMeta } from '../app/reset-password/confirm/layout';
import { metadata as inviteMeta } from '../app/invite/accept/layout';

// The form error flow on every page used before sign-in (docs rules 13 to 17): the submit button works at
// rest, a failed submit shows an error summary at the top whose links point at the fields, the fields carry
// aria-invalid and their message through aria-describedby, the title starts with "Error: ", focus moves to the
// summary, and what was typed stays.

const TOKEN = 'tok_0123456789abcdefghijklmnop';

type Case = { name: string; page: () => ReactElement; form: string; button: string; fill?: () => void;
  field: string; message: string; setup?: () => void };

const CASES: Case[] = [
  { name: 'sign in, empty', page: () => <LoginPage />, form: 'Sign in', button: 'Sign In',
    fill: () => fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'dr.patel' } }),
    field: 'Password', message: 'Enter your password.' },
  { name: 'sign up, empty', page: () => <SignupPage />, form: 'Sign up', button: 'Send verification link',
    field: 'Email address', message: 'Enter your email address.' },
  { name: 'reset request, not an address', page: () => <ResetPasswordRequestPage />,
    form: 'Request a password reset', button: 'Send reset link',
    fill: () => fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'not-an-address' } }),
    field: 'Email address', message: 'Enter a valid email address.' },
  { name: 'reset confirm, mismatch', page: () => <main><ResetPasswordConfirm token={TOKEN} /></main>,
    form: 'Choose a new password', button: 'Set new password',
    fill: () => {
      fireEvent.change(screen.getByLabelText('New password'), { target: { value: 'a long password!' } });
      fireEvent.change(screen.getByLabelText('Repeat the new password'), { target: { value: 'a long password?' } });
    },
    field: 'Repeat the new password', message: 'The two passwords do not match.' },
  { name: 'invite accept, short', page: () => <main><AcceptInviteForm token={TOKEN} /></main>,
    form: 'Accept invitation', button: 'Create account',
    fill: () => fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'short' } }),
    field: 'Password', message: 'Use at least 12 characters.' },
  { name: 'finish sign-up, half a date of birth', page: () => <CompletePage />, form: 'Set password',
    button: 'Finish sign-up', setup: () => sessionStorage.setItem(TOKEN_KEY, TOKEN),
    fill: () => {
      fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a-long-demo-password' } });
      fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: 'a-long-demo-password' } });
      fireEvent.change(screen.getByLabelText('Day'), { target: { value: '27' } });
    },
    field: 'Day', message: 'Enter a day, a month and a 4-digit year, for example 27 3 1980.' },
];

describe('anonymous form error flow', () => {
  for (const c of CASES) {
    it(c.name, async () => {
      const fetchMock = vi.fn();
      vi.stubGlobal('fetch', fetchMock);
      c.setup?.();
      document.title = 'Page | PredictiveCare';
      const { container } = render(c.page());
      const button = await screen.findByRole('button', { name: c.button });
      expect((button as HTMLButtonElement).disabled).toBe(false);
      expect(screen.getByRole('form', { name: c.form }).hasAttribute('novalidate')).toBe(true);
      c.fill?.();
      const typed = Array.from(container.querySelectorAll('input')).map(i => i.value);
      fireEvent.click(button);

      const summary = await screen.findByRole('alert', { name: 'There is a problem' });
      expect(document.activeElement).toBe(summary);
      expect(document.title.startsWith('Error: ')).toBe(true);
      const control = screen.getByLabelText(c.field);
      expect(within(summary).getByRole('link', { name: c.message }).getAttribute('href')).toBe(`#${control.id}`);
      expect(control.getAttribute('aria-invalid')).toBe('true');
      const described = (control.getAttribute('aria-describedby') || '').split(' ')
        .map(id => document.getElementById(id)?.textContent || '');
      expect(described).toContain(c.message);
      expect(Array.from(container.querySelectorAll('input')).map(i => i.value)).toEqual(typed);
      expect(fetchMock).not.toHaveBeenCalled();
      await expectNoAxeViolations(container);
      sessionStorage.clear();
    });
  }

  it('sign in: a refused login is linked to the username and keeps what was typed', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"no"}', { status: 401 })));
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'dr.patel' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getByRole('link').textContent).toMatch(/^Invalid credentials/);
    expect((screen.getByLabelText('Username') as HTMLInputElement).value).toBe('dr.patel');
    expect((screen.getByLabelText('Password') as HTMLInputElement).value).toBe('wrong');
  });
});

describe('anonymous pages', () => {
  it('give every page one h1', () => {
    for (const page of [<LoginPage key="l" />, <SignupPage key="s" />, <ResetPasswordRequestPage key="r" />]) {
      const { unmount } = render(page);
      expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
      unmount();
    }
  });

  it('give every page a browser tab title of its own', () => {
    const titles = [rootMeta, signupMeta, verifyMeta, completeMeta, resetMeta, confirmMeta, inviteMeta]
      .map(m => String(m.title));
    expect(new Set(titles).size).toBe(titles.length);
    for (const t of titles) expect(t).toMatch(/^[A-Z][a-z].* \| PredictiveCare$/);
    expect(rootMeta.title).toBe('Sign in | PredictiveCare');
  });

  it('sign in has no axe violations at rest', async () => {
    const { container } = render(<LoginPage />);
    await expectNoAxeViolations(container);
  });
});
