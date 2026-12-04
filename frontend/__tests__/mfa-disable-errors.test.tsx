import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import TwoFactorPage from '../app/account/two-factor/page';
import { resetMe } from '../lib/session';
import { meFor, signIn } from './helpers/portal';

// The turn-off form on /account/two-factor: a wrong password is shown under the password field, a wrong code under
// the code field (backend/app/routers/mfa.py answers both with 400 and its own message).

function replies(routes: Record<string, [number, unknown]>) {
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const hit = routes[new URL(String(input)).pathname];
    return hit ? new Response(JSON.stringify(hit[1]), { status: hit[0] }) : new Response('{}', { status: 404 });
  }));
}

// the text of the error the field's aria-describedby points at, '' when it has none
function errorUnder(field: HTMLElement): string {
  const ids = (field.getAttribute('aria-describedby') || '').split(' ').filter(Boolean);
  return ids.map(id => document.getElementById(id)?.textContent || '').join(' ').trim();
}

async function turnOff(detail: string) {
  signIn('physician');
  replies({
    '/auth/mfa/status': [200, { applies: true, enrolled: true, pending: false, key_configured: true, recovery_codes_left: 10 }],
    '/auth/me': [200, { ...meFor('physician', 'dr.kim'), demo: false }],
    '/auth/mfa/disable': [400, { detail }],
  });
  render(<TwoFactorPage />);
  const password = await screen.findByLabelText('Password');
  const code = screen.getByLabelText('Code from the app, or a recovery code');
  fireEvent.change(password, { target: { value: 'wrong' } });
  fireEvent.change(code, { target: { value: '123456' } });
  fireEvent.click(screen.getByRole('button', { name: 'Turn off' }));
  await screen.findByRole('alert', { name: 'There is a problem' });
  return { password, code };
}

beforeEach(() => resetMe());
afterEach(() => { vi.restoreAllMocks(); });

describe('turn-off form errors', () => {
  it('a wrong password goes under the password field', async () => {
    const { password, code } = await turnOff('That password is not right.');
    expect(errorUnder(password)).toContain('That password is not right.');
    expect(password.getAttribute('aria-invalid')).toBe('true');
    expect(errorUnder(code)).toBe('');
    expect(code.getAttribute('aria-invalid')).not.toBe('true');
  });

  it('a wrong code stays under the code field', async () => {
    const { password, code } = await turnOff('That code is not right. Check your authenticator app and try again.');
    expect(errorUnder(code)).toContain('That code is not right.');
    expect(errorUnder(password)).toBe('');
  });
});
