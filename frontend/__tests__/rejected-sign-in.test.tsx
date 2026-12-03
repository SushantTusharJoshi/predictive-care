import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import LoginPage from '../app/page';
import SignInCodePage from '../app/sign-in/code/page';
import TwoFactorPage from '../app/account/two-factor/page';
import { api, ApiError } from '../lib/api';
import { resetMe } from '../lib/session';
import { meFor, signIn } from './helpers/portal';

// A rejected sign-in, code or password check shows its message and stays on the page (lib/api.ts ANSWERED_401);
// an expired session anywhere else still clears the stored session and goes back to sign-in.

const assign = vi.fn();

// answers by path with [status, body]; anything else is a 404
function replies(routes: Record<string, [number, unknown]>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const hit = routes[new URL(String(input)).pathname];
    return hit ? new Response(JSON.stringify(hit[1]), { status: hit[0] }) : new Response('{}', { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

beforeEach(() => {
  resetMe();
  assign.mockReset();
  Object.defineProperty(window, 'location', {
    value: { origin: 'http://localhost', pathname: '/', search: '', set href(v: string) { assign(v); } },
    writable: true, configurable: true,
  });
  localStorage.setItem('kept', 'yes'); // anything stored must survive a rejected check
});
afterEach(() => { sessionStorage.clear(); });

describe('sign-in', () => {
  it('a wrong password shows the message, keeps what was typed and does not reload', async () => {
    replies({ '/auth/login': [401, { detail: 'Invalid credentials' }] });
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'dr.patel' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('Invalid credentials');
    expect(assign).not.toHaveBeenCalled();
    expect(localStorage.getItem('kept')).toBe('yes');
    expect((screen.getByLabelText('Password') as HTMLInputElement).value).toBe('wrong');
  });

  it('api() hands the 401 back as an ApiError with the server message', async () => {
    replies({ '/auth/login': [401, { detail: 'Invalid credentials' }] });
    const err = await api('/auth/login', { method: 'POST', body: '{}' }).catch(e => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(401);
    expect(JSON.parse(err.message).detail).toBe('Invalid credentials');
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('code check', () => {
  it('a wrong code at the code step shows the message and does not reload', async () => {
    sessionStorage.setItem('mfa_token', 'challenge-1');
    replies({ '/auth/mfa/verify': [401, { detail: 'That code is not right. Check your authenticator app and try again.' }] });
    render(<SignInCodePage />);
    fireEvent.change(await screen.findByLabelText(/^Code/), { target: { value: '000000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Verify' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('not right');
    expect(assign).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('mfa_token')).toBe('challenge-1');
  });

  it('api() does not sign out on a wrong code either', async () => {
    replies({ '/auth/mfa/verify': [401, { detail: 'That code is not right.' }] });
    const err = await api('/auth/mfa/verify', { method: 'POST', body: '{}' }).catch(e => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(401);
    expect(assign).not.toHaveBeenCalled();
    expect(localStorage.getItem('kept')).toBe('yes');
  });
});

describe('enrol and disable password checks', () => {
  const me = { ...meFor('physician', 'dr.kim'), demo: false };

  it('a wrong password at enrolment shows the message and keeps the session', async () => {
    signIn('physician');
    replies({
      '/auth/mfa/status': [200, { applies: true, enrolled: false, pending: false, key_configured: true }],
      '/auth/me': [200, me],
      '/auth/mfa/enroll/start': [400, { detail: 'That password is not right.' }],
    });
    render(<TwoFactorPage />);
    fireEvent.change(await screen.findByLabelText(/Your password/), { target: { value: 'wrong' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set up two-factor sign-in' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('not right');
    expect(assign).not.toHaveBeenCalled();
    expect(localStorage.getItem('token')).toBe('test-token');
  });

  it('a wrong password when turning it off shows the message and keeps the session', async () => {
    signIn('physician');
    replies({
      '/auth/mfa/status': [200, { applies: true, enrolled: true, pending: false, key_configured: true, recovery_codes_left: 10 }],
      '/auth/me': [200, me],
      '/auth/mfa/disable': [400, { detail: 'That password is not right.' }],
    });
    render(<TwoFactorPage />);
    fireEvent.change(await screen.findByLabelText('Password'), { target: { value: 'wrong' } });
    fireEvent.change(screen.getByLabelText('Code from the app, or a recovery code'), { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Turn off' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('not right');
    expect(assign).not.toHaveBeenCalled();
    expect(localStorage.getItem('token')).toBe('test-token');
  });
});

describe('an expired session elsewhere', () => {
  it('still clears the stored session and goes back to sign-in', async () => {
    signIn('physician');
    replies({ '/patients': [401, { detail: 'Invalid or expired token' }] });
    await expect(api('/patients')).rejects.toThrow('Unauthorized');
    expect(assign).toHaveBeenCalledWith('/');
    expect(localStorage.getItem('token')).toBeNull();
    expect(localStorage.getItem('kept')).toBeNull();
  });

  it('on the two-factor page too: a 401 there means the session ended', async () => {
    signIn('physician');
    replies({ '/auth/mfa/enroll/start': [401, { detail: 'Invalid or expired token' }] });
    await expect(api('/auth/mfa/enroll/start', { method: 'POST', body: '{}' })).rejects.toThrow('Unauthorized');
    await waitFor(() => expect(assign).toHaveBeenCalledWith('/'));
    expect(localStorage.getItem('token')).toBeNull();
  });
});
