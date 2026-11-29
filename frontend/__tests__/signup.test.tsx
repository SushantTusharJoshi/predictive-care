import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import SignupPage from '../app/signup/page';
import VerifyPage from '../app/signup/verify/page';
import CompletePage from '../app/signup/complete/page';
import { TOKEN_KEY } from '../app/signup/shared';

// Email sign-up pages with a mocked fetch: /signup, /signup/verify, /signup/complete.

const TOKEN = 'tok_abcdefghijklmnopqrstuvwxyz0123456789';
const GENERIC = 'If this address can receive mail, a verification link is on its way.';

function mockFetch(status: number, body: object) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json' },
  }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function call(fetchMock: ReturnType<typeof mockFetch>, i = 0) {
  const [input, init] = fetchMock.mock.calls[i] as unknown as [string, RequestInit | undefined];
  return { url: new URL(String(input)), init: init || {} };
}

afterEach(() => {
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
});

// A field error appears twice by design (rules 15 and 16): as a link in the error summary at the top that points
// at the control, and inline under the control, tied to it with aria-describedby and aria-invalid.
function expectFieldError(control: HTMLElement, message: string) {
  const summary = screen.getByRole('alert');
  expect(within(summary).getByRole('link', { name: message }).getAttribute('href')).toBe(`#${control.id}`);
  expect(control.getAttribute('aria-invalid')).toBe('true');
  const described = (control.getAttribute('aria-describedby') || '').split(' ')
    .map(id => document.getElementById(id)?.textContent || '').join(' ');
  expect(described).toContain(message);
}

function dobBox(part: 'Day' | 'Month' | 'Year') {
  return within(screen.getByRole('group', { name: 'Date of birth (optional)' })).getByLabelText(part);
}

describe('/signup', () => {
  async function submit(email: string) {
    render(<SignupPage />);
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: email } });
    fireEvent.click(screen.getByRole('button', { name: 'Send verification link' }));
  }

  it('posts the email and shows the generic check-your-email answer', async () => {
    const fetchMock = mockFetch(202, { status: 'accepted', message: GENERIC, request_id: 'r1' });
    await submit('  new@example.org ');
    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeTruthy();
    expect(screen.getByRole('status').textContent).toBe(GENERIC);
    expect(screen.queryByText('Demo mode')).toBeNull();
    const { url, init } = call(fetchMock);
    expect(url.pathname).toBe('/onboarding/start');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ email: 'new@example.org' });
  });

  it('shows the verification link with a demo mode note when the API returns one (console mode)', async () => {
    const link = `http://localhost:3000/signup/verify?token=${TOKEN}`;
    mockFetch(202, { status: 'accepted', message: GENERIC, verification_link: link });
    await submit('new@example.org');
    expect(await screen.findByText('Demo mode')).toBeTruthy();
    expect(screen.getByText(/EMAIL_PROVIDER=console/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Open the verification link' }).getAttribute('href')).toBe(link);
  });

  it('explains an invalid email', async () => {
    mockFetch(422, { detail: [] });
    await submit('nope@x');
    await screen.findByRole('alert');
    expectFieldError(screen.getByLabelText('Email address'), 'Enter a valid email address.');
    expect(document.title).toMatch(/^Error: /);
    expect(document.activeElement).toBe(screen.getByRole('alert'));
    expect((screen.getByLabelText('Email address') as HTMLInputElement).value).toBe('nope@x');
  });

  it('links back to sign in', () => {
    render(<SignupPage />);
    expect(screen.getByRole('link', { name: /already have an account/i }).getAttribute('href')).toBe('/');
  });
});

describe('/signup/verify', () => {
  it('does not call the API until Verify is pressed, then saves the token for the next step', async () => {
    window.history.replaceState(null, '', `/signup/verify?token=${TOKEN}`);
    const fetchMock = mockFetch(200, { status: 'verified' });
    render(<VerifyPage />);
    const button = await screen.findByRole('button', { name: 'Verify' });
    await new Promise(r => setTimeout(r, 20));
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(button);
    expect(await screen.findByRole('heading', { name: 'Email verified' })).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const { url, init } = call(fetchMock);
    expect(url.pathname).toBe('/onboarding/verify');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ token: TOKEN });
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe(TOKEN);
    expect(window.location.search).toBe('');
    expect(screen.getByRole('link', { name: 'Continue' }).getAttribute('href')).toBe('/signup/complete');
  });

  // L-6 (docs/security/review-2026-11-29.md): proxy and platform logs record request URLs, so the token goes
  // only in the POST body.
  it('sends the token in a POST body, never in a request URL', async () => {
    window.history.replaceState(null, '', `/signup/verify?token=${TOKEN}`);
    const fetchMock = mockFetch(200, { status: 'verified' });
    render(<VerifyPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Verify' }));
    await screen.findByRole('heading', { name: 'Email verified' });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    for (const [input, init] of fetchMock.mock.calls as unknown as [string, RequestInit][]) {
      expect(String(input)).not.toContain(TOKEN);
      expect(String(input)).not.toContain('token');
      expect((init || {}).method).toBe('POST');
      expect(String(init.body)).toContain(TOKEN);
    }
  });

  it('shows the generic invalid answer for a used or expired link', async () => {
    window.history.replaceState(null, '', `/signup/verify?token=${TOKEN}`);
    mockFetch(400, { status: 'invalid_or_expired' });
    render(<VerifyPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Verify' }));
    expect((await screen.findByRole('alert')).textContent).toMatch(/invalid or has expired/);
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('asks to start again when the link has no token', async () => {
    const fetchMock = mockFetch(200, {});
    render(<VerifyPage />);
    expect(await screen.findByRole('link', { name: 'Start again' })).toBeTruthy();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('/signup/complete', () => {
  function fill(password: string, confirm = password) {
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: password } });
    fireEvent.change(screen.getByLabelText('Confirm password'), { target: { value: confirm } });
    fireEvent.click(screen.getByRole('button', { name: 'Finish sign-up' }));
  }

  it('sets the password, signs the patient in and sends them to /portal/patient', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = vi.fn(async (input: string) => new Response(JSON.stringify(
      new URL(String(input)).pathname === '/auth/login'
        ? { token: 'jwt-1', role: 'patient', name: 'Patient', username: 'new@example.org', demo: false }
        : { status: 'linked', mrn: 'PC-0000042', username: 'new@example.org', display_name: null },
    ), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');

    expect((await screen.findByTestId('linked-mrn')).textContent).toBe('MRN PC-0000042');
    expect(screen.getByRole('link', { name: 'Open my patient portal' }).getAttribute('href')).toBe('/portal/patient');
    const complete = call(fetchMock as any, 0);
    expect(complete.url.pathname).toBe('/onboarding/complete');
    expect(JSON.parse(String(complete.init.body))).toEqual({ token: TOKEN, password: 'a-long-demo-password' });
    const login = call(fetchMock as any, 1);
    expect(login.url.pathname).toBe('/auth/login');
    expect(JSON.parse(String(login.init.body))).toEqual({ username: 'new@example.org', password: 'a-long-demo-password' });
    expect(localStorage.getItem('token')).toBe('jwt-1');
    expect(localStorage.getItem('role')).toBe('patient');
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('falls back to the login page when the automatic sign-in fails', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    vi.stubGlobal('fetch', vi.fn(async (input: string) => new URL(String(input)).pathname === '/auth/login'
      ? new Response('{}', { status: 401 })
      : new Response(JSON.stringify({ status: 'linked', mrn: 'PC-0000042', username: 'new@example.org' }),
        { status: 200 })));
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');
    expect(await screen.findByRole('link', { name: 'Go to patient portal login' })).toBeTruthy();
    expect(localStorage.getItem('token')).toBeNull();
  });

  it('checks length and match before calling the API', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(200, {});
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('short');
    expect((await screen.findByRole('alert')).textContent).toMatch(/at least 12/);
    fill('a-long-demo-password', 'a-different-password');
    expect((await screen.findByRole('alert')).textContent).toMatch(/do not match/);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the invalid answer when the token is rejected or missing', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    mockFetch(400, { status: 'invalid_or_expired' });
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');
    expect((await screen.findByRole('alert')).textContent).toMatch(/invalid or has expired/);

    sessionStorage.clear();
    render(<CompletePage />);
    await waitFor(() => expect(screen.getAllByRole('link', { name: 'Start again' }).length).toBe(2));
  });

  it('labels every profile field optional and sends only the filled ones', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(400, { status: 'invalid_or_expired' });
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    for (const label of ['First name (optional)', 'Last name (optional)',
      'Phone (optional)', 'Visit type (optional)', 'Visit date (optional)']) {
      expect(screen.getByLabelText(label)).toBeTruthy();
    }
    // rule 17: the date of birth is three boxes under one legend, not a date picker, and starts empty
    for (const part of ['Day', 'Month', 'Year'] as const) expect((dobBox(part) as HTMLInputElement).value).toBe('');
    expect(screen.getByText('Upcoming visit (if any)')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('First name (optional)'), { target: { value: "Ana O'Neil" } });
    fill('a-long-demo-password');
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(JSON.parse(String(call(fetchMock as any, 0).init.body)))
      .toEqual({ token: TOKEN, password: 'a-long-demo-password', first_name: "Ana O'Neil" });
  });

  it('shows inline field errors and does not call the API', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(200, {});
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fireEvent.change(screen.getByLabelText('First name (optional)'), { target: { value: 'J0rdan' } });
    fireEvent.change(screen.getByLabelText('Phone (optional)'), { target: { value: '12' } });
    fireEvent.change(dobBox('Day'), { target: { value: '1' } });
    fireEvent.change(dobBox('Month'), { target: { value: '1' } });
    fireEvent.change(dobBox('Year'), { target: { value: '2999' } });
    fireEvent.change(screen.getByLabelText('Visit date (optional)'), { target: { value: '2000-01-01' } });
    fill('a-long-demo-password');
    await screen.findByRole('alert');
    expectFieldError(screen.getByLabelText('First name (optional)'),
      'First name can use letters, spaces, hyphens and apostrophes only.');
    expectFieldError(screen.getByLabelText('Phone (optional)'), 'Use 7 to 15 digits, with an optional leading +.');
    expectFieldError(dobBox('Day'), 'Date of birth cannot be in the future.');
    expectFieldError(screen.getByLabelText('Visit date (optional)'), 'The visit date cannot be in the past.');
    expect(dobBox('Year').getAttribute('aria-invalid')).toBe('true');
    expect((dobBox('Year') as HTMLInputElement).value).toBe('2999');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('asks for a visit type when only a visit date is given', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(200, {});
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    const soon = new Date(Date.now() + 5 * 86400000).toISOString().slice(0, 10);
    fireEvent.change(screen.getByLabelText('Visit date (optional)'), { target: { value: soon } });
    fill('a-long-demo-password');
    await screen.findByRole('alert');
    expectFieldError(screen.getByLabelText('Visit type (optional)'), 'Choose a visit type for this date.');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the server field errors from a 422', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    mockFetch(422, { status: 'invalid', errors: { last_name: 'Last name must be 1 to 50 characters.' } });
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');
    await screen.findByRole('alert');
    expectFieldError(screen.getByLabelText('Last name (optional)'), 'Last name must be 1 to 50 characters.');
  });
});
