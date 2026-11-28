import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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
    expect((await screen.findByRole('alert')).textContent).toBe('Enter a valid email address.');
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
    expect(url.searchParams.get('token')).toBe(TOKEN);
    expect(init.method ?? 'GET').toBe('GET');
    expect(sessionStorage.getItem(TOKEN_KEY)).toBe(TOKEN);
    expect(window.location.search).toBe('');
    expect(screen.getByRole('link', { name: 'Continue' }).getAttribute('href')).toBe('/signup/complete');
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

  it('sets the password, then shows the linked MRN and a button to the patient portal login', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(200, { status: 'linked', mrn: 'PC-0000042', display_name: null });
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');

    expect((await screen.findByTestId('linked-mrn')).textContent).toBe('MRN PC-0000042');
    expect(screen.getByRole('link', { name: 'Go to patient portal login' }).getAttribute('href')).toBe('/');
    const { url, init } = call(fetchMock);
    expect(url.pathname).toBe('/onboarding/complete');
    expect(JSON.parse(String(init.body))).toEqual({ token: TOKEN, password: 'a-long-demo-password' });
    expect(sessionStorage.getItem(TOKEN_KEY)).toBeNull();
  });

  it('checks length and match before calling the API', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    const fetchMock = mockFetch(200, {});
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('short');
    expect((await screen.findByRole('alert')).textContent).toMatch(/at least 10/);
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

  it('says when no demo patient record is free', async () => {
    sessionStorage.setItem(TOKEN_KEY, TOKEN);
    mockFetch(409, { status: 'unavailable', message: 'No demo patient record is free right now.' });
    render(<CompletePage />);
    await screen.findByRole('heading', { name: 'Set your password' });
    fill('a-long-demo-password');
    expect((await screen.findByRole('alert')).textContent).toBe('No demo patient record is free right now.');
  });
});
