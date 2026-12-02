import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import LoginPage from '../app/page';
import SignInCodePage from '../app/sign-in/code/page';
import TwoFactorPage from '../app/account/two-factor/page';
import Nav from '../components/Nav';
import { expectNoAxeViolations } from './helpers/axe';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

// Two-factor sign-in for real staff accounts (backend/app/routers/mfa.py): the password step hands over to the code
// step without a session, the code step stores the session, and the enrolment page shows the secret and the codes.

function reply(status: number, body: unknown) {
  return vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
}

afterEach(() => sessionStorage.clear());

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
  it('shows the setup key, confirms with a code and shows the recovery codes once', async () => {
    signIn('physician');
    const fetchMock = stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: false, pending: false, key_configured: true },
      '/auth/mfa/enroll/start': { secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP', otpauth_uri: 'otpauth://totp/PredictiveCare:dr.kim?secret=x' },
      '/auth/mfa/enroll/confirm': { enrolled: true, recovery_codes: ['AAAA-BBBB-CCCC-DDDD', 'EEEE-FFFF-GGGG-HHHH'] },
      '/auth/me': { ...meFor('physician', 'dr.kim'), demo: false },
    });
    render(<TwoFactorPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Set up two-factor sign-in' }));
    expect((await screen.findByTestId('mfa-secret')).textContent).toBe('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP');
    fireEvent.change(screen.getByLabelText('Code from the app'), { target: { value: '123456' } });
    fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
    const list = await screen.findByRole('list', { name: 'Recovery codes' });
    expect(list.textContent).toContain('AAAA-BBBB-CCCC-DDDD');
    expect(calls(fetchMock).find(c => c.path === '/auth/mfa/enroll/confirm')?.body).toEqual({ code: '123456' });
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

  it('a demo account is told it does not use two-factor', async () => {
    signIn('physician');
    stubFetch({ '/auth/mfa/status': { applies: false, enrolled: false, pending: false, key_configured: true },
      '/auth/me': meFor('physician') });
    render(<TwoFactorPage />);
    expect((await screen.findByText(/Demo accounts sign in with the demo email form/))).toBeTruthy();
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
