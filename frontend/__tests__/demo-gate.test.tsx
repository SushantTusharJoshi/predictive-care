import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import LoginPage from '../app/page';
import AdminPage from '../app/admin/page';
import DemoPage, { DEFAULT_DEMO_ACCOUNT, demoAccountFrom } from '../app/demo/page';
import Nav, { DEMO_BANNER_TEXT } from '../components/Nav';
import { DEMO_NOTE } from '../app/SignInPage';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { calls, meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// Demo sign-in without an email gate (owner decision 2026-12-17): one click on the sign-in page, the /demo link
// that opens the app with no click at all, and the banner every page shows while a demo account is signed in.

function renderLogin() {
  document.documentElement.lang = 'en';
  document.title = 'Sign in | PredictiveCare';
  return render(<LoginPage />);
}

const demoButton = (name: string) => screen.getByRole('button', { name });

function reply(status: number, body: unknown) {
  return vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
}

beforeEach(() => { localStorage.clear(); resetMe(); });

describe('one-click demo sign-in', () => {
  it('has no email field or consent box, says it is synthetic data, and every demo button is ready', async () => {
    const { container } = renderLogin();
    expect(screen.queryByLabelText('Email address')).toBeNull();
    expect(screen.queryByRole('checkbox')).toBeNull();
    const section = screen.getByRole('region', { name: 'Demo accounts: one-click sign-in' });
    expect(within(section).getByText(DEMO_NOTE)).toBeTruthy();
    for (const name of ['physician', 'admin', 'patient1']) expect((demoButton(name) as HTMLButtonElement).disabled).toBe(false);
    expect(container.textContent).not.toMatch(/\u2014/);
    await expectNoAxeViolations(container);
  });

  it('one click signs in through /auth/demo-login with the account name only, never /auth/login', async () => {
    const fetchMock = reply(200, { token: 't', role: 'physician', name: 'Dr. Anita Patel', username: 'dr.patel', demo: false });
    vi.stubGlobal('fetch', fetchMock);
    renderLogin();
    fireEvent.click(demoButton('dr.patel'));
    await waitFor(() => expect(localStorage.getItem('token')).toBe('t'));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(new URL(String(url)).pathname).toBe('/auth/demo-login');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ username: 'dr.patel' });
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('says to wait after too many demo sign-ins', async () => {
    vi.stubGlobal('fetch', reply(429, { status: 'rate_limited', message: 'Too many requests. Try again later.' }));
    renderLogin();
    fireEvent.click(demoButton('patient1'));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(summary.textContent).toContain('Too many demo sign-ins. Wait a few minutes, then try again.');
  });

  it('points a demo name typed into the sign-in form to the demo buttons', async () => {
    vi.stubGlobal('fetch', reply(403, { detail: 'Demo accounts sign in with the demo buttons on the sign-in page.' }));
    renderLogin();
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'physician' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'physician' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getByRole('link').textContent).toMatch(/^Demo accounts sign in with the demo buttons below/);
  });
});

describe('/demo link', () => {
  it('picks the demo physician, or a named demo account, and never a real name', () => {
    expect(DEFAULT_DEMO_ACCOUNT).toBe('physician');
    expect(demoAccountFrom('')).toBe('physician');
    expect(demoAccountFrom('?as=nurse')).toBe('nurse');
    expect(demoAccountFrom('?as=it.admin')).toBe('physician');
    expect(demoAccountFrom('?as=')).toBe('physician');
  });

  it('signs in on open with no click: one POST with the name only, then a session is stored', async () => {
    const fetchMock = reply(200, { token: 'demo-t', role: 'physician', name: 'Dr. General', username: 'physician', demo: false });
    vi.stubGlobal('fetch', fetchMock);
    const { container } = render(<DemoPage />);
    expect(screen.getByRole('status').textContent).toMatch(/synthetic data/);
    await waitFor(() => expect(localStorage.getItem('token')).toBe('demo-t'));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(new URL(String(url)).pathname).toBe('/auth/demo-login');
    expect(JSON.parse(String(init?.body))).toEqual({ username: 'physician' });
    await expectNoAxeViolations(container);
  });

  it('shows a plain error and the way back when the demo cannot open', async () => {
    vi.stubGlobal('fetch', reply(503, { detail: 'down' }));
    render(<DemoPage />);
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(summary.textContent).toContain('The demo could not open.');
    expect(screen.getByRole('link', { name: 'Go to the sign-in page' }).getAttribute('href')).toBe('/');
    expect(localStorage.getItem('token')).toBeNull();
  });
});

describe('demo banner', () => {
  it('shows on every page while a demo account is signed in', async () => {
    signIn('physician');
    stubFetch({ '/auth/me': meFor('physician', 'physician') });
    render(<Nav />);
    const banner = await screen.findByTestId('demo-banner');
    expect(banner.textContent).toContain('Demo with synthetic data.');
    expect(banner.textContent).toContain(DEMO_BANNER_TEXT);
    expect(DEMO_BANNER_TEXT).toMatch(/production version sits behind sign-in/);
  });

  it('is not shown to a real account', async () => {
    signIn('physician');
    stubFetch({ '/auth/me': meFor('physician', 'dr.real') });
    render(<Nav />);
    await screen.findByTestId('header-role');
    expect(screen.queryByTestId('demo-banner')).toBeNull();
  });
});

describe('admin demo sign-ins tab', () => {
  const PAGE = { total: 2, page: 1, page_size: 50, retention_days: 90 };

  function openTab(body: unknown) {
    signIn('admin');
    stubResizeObserver();
    const fetchMock = stubFetch({ '/audit': { events: [] }, '/models/metrics': {}, '/stats': {}, '/admin/demo-leads': body });
    window.history.pushState({}, '', '/admin?tab=leads');
    const view = render(<AdminPage />);
    return { fetchMock, ...view };
  }

  it('lists the leads newest first in a real table, and fetches them only while the tab is open', async () => {
    const { fetchMock, container } = openTab({ ...PAGE, masked: false, leads: [
      { email: 'new@example.com', created_at: '2026-11-30T10:00:00+00:00', consent: true },
      { email: 'old@example.com', created_at: '2026-11-29T09:00:00+00:00', consent: true }] });
    const table = await screen.findByRole('table', { name: 'Demo sign-in emails' });
    expect(within(table).getAllByRole('columnheader').map(h => h.textContent)).toEqual(['Signed in', 'Email', 'Follow-up consent']);
    expect(within(table).getAllByRole('rowheader').map(h => h.textContent)).toEqual(['2026-11-30 10:00:00', '2026-11-29 09:00:00']);
    expect(within(table).getByText('new@example.com')).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.path === '/admin/demo-leads')).toHaveLength(1);
    expect(screen.queryByText(/masked for the demo admin/)).toBeNull();
    await expectNoAxeViolations(container);
  });

  it('says so when the addresses are masked for the demo admin', async () => {
    openTab({ ...PAGE, total: 1, masked: true, leads: [{ email_masked: 'v***@example.com', created_at: null, consent: true }] });
    expect(await screen.findByText('v***@example.com')).toBeTruthy();
    expect(screen.getByText(/masked for the demo admin account/)).toBeTruthy();
  });
});
