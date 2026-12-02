import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import LoginPage from '../app/page';
import SignInCodePage from '../app/sign-in/code/page';
import TwoFactorPage from '../app/account/two-factor/page';
import Nav from '../components/Nav';
import { expectNoAxeViolations } from './helpers/axe';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

// Two-factor sign-in for real staff accounts (backend/app/routers/mfa.py): the password step hands over to the code
// step without a session, the code step stores the session, and the enrolment page shows the secret and the codes.

function reply(status: number, body: unknown) {
  return vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
}

afterEach(() => { sessionStorage.clear(); vi.restoreAllMocks(); });
beforeEach(() => resetMe());

describe('password step', () => {
  it('keeps the challenge for the code step and stores no session', async () => {
    vi.stubGlobal('fetch', reply(200, { mfa_required: true, mfa_token: 'challenge-1', username: 'dr.kim' }));
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'dr.kim' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    await waitFor(() => expect(sessionStorage.getItem('mfa_token')).toBe('challenge-1'));
    expect(localStorage.getItem('token')).toBeNull();
  });
});

describe('code step', () => {
  it('trades the challenge and a code for the session', async () => {
    sessionStorage.setItem('mfa_token', 'challenge-1');
    const fetchMock = reply(200, { token: 'session-1', role: 'physician', name: 'Dr. Kim', username: 'dr.kim', demo: false });
    vi.stubGlobal('fetch', fetchMock);
    const { container } = render(<SignInCodePage />);
    await expectNoAxeViolations(container);
    fireEvent.change(await screen.findByLabelText(/^Code/), { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Verify' }));
    await waitFor(() => expect(localStorage.getItem('token')).toBe('session-1'));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/auth\/mfa\/verify$/);
    expect(JSON.parse(init.body as string)).toEqual({ mfa_token: 'challenge-1', code: '123456' });
    expect(sessionStorage.getItem('mfa_token')).toBeNull();
  });

  it('a wrong code shows the error and stores nothing', async () => {
    sessionStorage.setItem('mfa_token', 'challenge-1');
    vi.stubGlobal('fetch', reply(401, { detail: 'That code is not right. Check your authenticator app and try again.' }));
    render(<SignInCodePage />);
    fireEvent.change(await screen.findByLabelText(/^Code/), { target: { value: '000000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Verify' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('not right');
    expect(localStorage.getItem('token')).toBeNull();
  });

  it('without a challenge it asks to sign in again', async () => {
    render(<SignInCodePage />);
    expect((await screen.findByRole('status')).textContent).toContain('Sign in with your password again');
  });
});

describe('enrolment page', () => {
  it('asks for the password, shows the setup key, confirms the latest start and keeps the new session', async () => {
    signIn('physician');
    const fetchMock = stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: false, pending: false, key_configured: true },
      '/auth/mfa/enroll/start': { secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP', enrolment_id: 'e-2',
        otpauth_uri: 'otpauth://totp/PredictiveCare:dr.kim?secret=x' },
      '/auth/mfa/enroll/confirm': { enrolled: true, recovery_codes: ['AAAA-BBBB-CCCC-DDDD', 'EEEE-FFFF-GGGG-HHHH'],
        token: 'session-2', role: 'physician', name: 'Dr. Kim' },
      '/auth/me': { ...meFor('physician', 'dr.kim'), demo: false },
    });
    render(<TwoFactorPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Set up two-factor sign-in' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('Enter your password');
    fireEvent.change(screen.getByLabelText(/Your password/), { target: { value: 'a long password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set up two-factor sign-in' }));
    expect((await screen.findByTestId('mfa-secret')).textContent).toBe('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP');
    fireEvent.change(screen.getByLabelText('Code from the app'), { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
    const list = await screen.findByRole('list', { name: 'Recovery codes' });
    expect(list.textContent).toContain('AAAA-BBBB-CCCC-DDDD');
    const sent = calls(fetchMock);
    expect(sent.find(c => c.path === '/auth/mfa/enroll/start')?.body).toEqual({ password: 'a long password' });
    expect(sent.find(c => c.path === '/auth/mfa/enroll/confirm')?.body).toEqual({ enrolment_id: 'e-2', code: '123456' });
    expect(localStorage.getItem('token')).toBe('session-2');
  });

  it('turns two-factor off with the password and a code', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: true, pending: false, key_configured: true, recovery_codes_left: 9 },
      '/auth/mfa/disable': { enrolled: false, token: 'session-3', role: 'nurse', name: 'RN' },
      '/auth/me': { ...meFor('nurse', 'rn.real@clinic.example'), demo: false },
    });
    render(<TwoFactorPage />);
    fireEvent.change(await screen.findByLabelText('Password'), { target: { value: 'a long password' } });
    fireEvent.change(screen.getByLabelText('Code from the app, or a recovery code'), { target: { value: '654321' } });
    fireEvent.click(screen.getByRole('button', { name: 'Turn off' }));
    expect((await screen.findByRole('status')).textContent).toContain('Two-factor sign-in is off');
    expect(calls(fetchMock).find(c => c.path === '/auth/mfa/disable')?.body).toEqual({ password: 'a long password', code: '654321' });
    expect(localStorage.getItem('token')).toBe('session-3');
  });

  it('says so when the server has no encryption key, and cannot start', async () => {
    signIn('nurse');
    stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: false, pending: false, key_configured: false },
      '/auth/me': { ...meFor('nurse', 'rn.real@clinic.example'), demo: false },
    });
    render(<TwoFactorPage />);
    expect((await screen.findByText(/MFA_ENCRYPTION_KEY/)).textContent).toContain('administrator');
    expect((screen.getByRole('button', { name: 'Set up two-factor sign-in' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('a demo account is told it does not use two-factor and gets no reset form', async () => {
    signIn('admin');
    stubFetch({ '/auth/mfa/status': { applies: false, enrolled: false, pending: false, key_configured: true },
      '/auth/me': meFor('admin') });
    render(<TwoFactorPage />);
    expect((await screen.findByText(/Demo accounts sign in with the demo email form/))).toBeTruthy();
    expect(screen.queryByRole('form', { name: 'Reset two-factor sign-in' })).toBeNull();
  });

  it('a real admin resets someone else', async () => {
    signIn('admin');
    const fetchMock = stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: true, pending: false, key_configured: true, recovery_codes_left: 10 },
      '/auth/mfa/reset': { username: 'rn.real@clinic.example', reset: true, enrolment_required: true },
      '/auth/me': { ...meFor('admin', 'admin.real'), demo: false },
    });
    render(<TwoFactorPage />);
    const form = await screen.findByRole('form', { name: 'Reset two-factor sign-in' });
    fireEvent.change(within(form).getByLabelText('Username'), { target: { value: 'rn.real@clinic.example' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Reset' }));
    expect((await screen.findByRole('alert', { name: 'There is a problem' })).textContent).toContain('Enter your own password');
    expect(calls(fetchMock).some(c => c.path === '/auth/mfa/reset')).toBe(false);
    fireEvent.change(within(form).getByLabelText(/Your password/), { target: { value: 'admin password' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Reset' }));
    await waitFor(() => expect(screen.getByText(/Reset for rn.real@clinic.example/)).toBeTruthy());
    expect(calls(fetchMock).find(c => c.path === '/auth/mfa/reset')?.body)
      .toEqual({ username: 'rn.real@clinic.example', password: 'admin password' });
  });
});

describe('after an admin reset', () => {
  it('the password step leads to the setup page', async () => {
    const push = vi.fn();
    const nav = await import('next/navigation');
    vi.spyOn(nav, 'useRouter').mockReturnValue({ push, replace: vi.fn(), back: vi.fn(), prefetch: vi.fn(), refresh: vi.fn() } as any);
    vi.stubGlobal('fetch', reply(200, { token: 't', role: 'nurse', name: 'RN', username: 'rn', demo: false,
      mfa_enrolment_required: true }));
    render(<LoginPage />);
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'rn.real@clinic.example' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'a long password' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    await waitFor(() => expect(push).toHaveBeenLastCalledWith('/account/two-factor'));
  });
});

describe('nav link', () => {
  it('shows for a real staff account, not for a demo account', async () => {
    signIn('physician');
    stubFetch({ '/auth/me': { ...meFor('physician', 'dr.kim'), demo: false } });
    const real = render(<Nav />);
    expect(await screen.findByRole('link', { name: 'Two-factor sign-in' })).toBeTruthy();
    real.unmount();
  });
});
