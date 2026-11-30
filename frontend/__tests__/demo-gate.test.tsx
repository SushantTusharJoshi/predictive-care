import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import LoginPage from '../app/page';
import AdminPage from '../app/admin/page';
import { DEMO_CONSENT_TEXT, DEMO_PRIVACY_TEXT } from '../app/SignInPage';
import { expectNoAxeViolations } from './helpers/axe';
import { calls, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// The demo buttons need an email and consent (POST /auth/demo-login): the field states at rest, the error flow
// of a click without them (docs/ui/rules.md 13 to 16), and what the page sends and shows for the server's answers.

const EMAIL = 'Visitor@Example.com';

function renderLogin() {
  document.documentElement.lang = 'en';
  document.title = 'Sign in | PredictiveCare';
  return render(<LoginPage />);
}

const email = () => screen.getByLabelText('Email address') as HTMLInputElement;
const consent = () => screen.getByLabelText(DEMO_CONSENT_TEXT) as HTMLInputElement;
const demoButton = (name: string) => screen.getByRole('button', { name });

function describedText(el: HTMLElement): string[] {
  return (el.getAttribute('aria-describedby') || '').split(' ').filter(Boolean)
    .map(id => document.getElementById(id)?.textContent || '');
}

function reply(status: number, body: unknown) {
  return vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify(body), { status }));
}

describe('demo sign-in gate', () => {
  it('shows a labelled email field, the privacy line and an unticked consent box; the buttons work at rest', async () => {
    const { container } = renderLogin();
    expect(email().type).toBe('email');
    expect(email().getAttribute('aria-required')).toBe('true');
    expect(describedText(email())).toContain(DEMO_PRIVACY_TEXT);
    expect(consent().type).toBe('checkbox');
    expect(consent().checked).toBe(false);
    expect(email().getAttribute('aria-invalid')).toBeNull();
    for (const name of ['physician', 'admin', 'patient1']) expect((demoButton(name) as HTMLButtonElement).disabled).toBe(false);
    // the gate sits above the buttons
    const section = screen.getByRole('region', { name: 'Demo accounts: one-click sign-in' });
    expect(email().compareDocumentPosition(within(section).getByRole('button', { name: 'physician' }))
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(container.textContent).not.toMatch(/—/);
    await expectNoAxeViolations(container);
  });

  it('a click without email and consent: summary with links, inline errors, "Error:" title, focus moved', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const { container } = renderLogin();
    fireEvent.click(demoButton('nurse'));

    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(document.activeElement).toBe(summary);
    expect(document.title.startsWith('Error: ')).toBe(true);
    const emailMsg = 'Enter your email address to use a demo account.';
    const consentMsg = 'Tick the box to agree to follow-up about PredictiveCare.';
    expect(within(summary).getByRole('link', { name: emailMsg }).getAttribute('href')).toBe('#demo-email');
    expect(within(summary).getByRole('link', { name: consentMsg }).getAttribute('href')).toBe('#demo-consent');
    expect(email().getAttribute('aria-invalid')).toBe('true');
    expect(describedText(email())).toContain(emailMsg);
    expect(consent().getAttribute('aria-invalid')).toBe('true');
    expect(describedText(consent())).toContain(consentMsg);
    expect(fetchMock).not.toHaveBeenCalled();
    expect((demoButton('nurse') as HTMLButtonElement).disabled).toBe(false);
    await expectNoAxeViolations(container);
  });

  it('keeps what was typed and flags only the address when it is not valid', async () => {
    vi.stubGlobal('fetch', vi.fn());
    renderLogin();
    fireEvent.change(email(), { target: { value: 'not-an-address' } });
    fireEvent.click(consent());
    fireEvent.click(demoButton('physician'));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getAllByRole('link').map(a => a.textContent))
      .toEqual(['Enter a valid email address, like name@example.com.']);
    expect(email().value).toBe('not-an-address');
    expect(consent().checked).toBe(true);
    expect(consent().getAttribute('aria-invalid')).toBeNull();
  });

  it('signs in through /auth/demo-login with the email and consent, never /auth/login', async () => {
    const fetchMock = reply(200, { token: 't', role: 'physician', name: 'Dr. General', username: 'physician', demo: false });
    vi.stubGlobal('fetch', fetchMock);
    renderLogin();
    fireEvent.change(email(), { target: { value: `  ${EMAIL} ` } });
    fireEvent.click(consent());
    fireEvent.click(demoButton('dr.patel'));
    await waitFor(() => expect(localStorage.getItem('token')).toBe('t'));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(new URL(String(url)).pathname).toBe('/auth/demo-login');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({ username: 'dr.patel', email: EMAIL, consent: true });
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('shows a server refusal on the field it names', async () => {
    vi.stubGlobal('fetch', reply(400, { detail: 'Enter a valid email address, like name@example.com.', field: 'email' }));
    renderLogin();
    fireEvent.change(email(), { target: { value: 'someone@example.invalid' } });
    fireEvent.click(consent());
    fireEvent.click(demoButton('admin'));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getByRole('link').getAttribute('href')).toBe('#demo-email');
    expect(email().getAttribute('aria-invalid')).toBe('true');
    expect(email().value).toBe('someone@example.invalid');
  });

  it('says to wait after too many demo sign-ins', async () => {
    vi.stubGlobal('fetch', reply(429, { status: 'rate_limited', message: 'Too many requests. Try again later.' }));
    renderLogin();
    fireEvent.change(email(), { target: { value: EMAIL } });
    fireEvent.click(consent());
    fireEvent.click(demoButton('patient1'));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(summary.textContent).toContain('Too many demo sign-ins. Wait a few minutes, then try again.');
    expect(within(summary).queryByRole('link')).toBeNull();
  });

  it('points a demo name typed into the sign-in form to the demo section', async () => {
    vi.stubGlobal('fetch', reply(403, { detail: 'Demo accounts sign in with the demo section of the sign-in page.' }));
    renderLogin();
    fireEvent.change(screen.getByLabelText('Username'), { target: { value: 'physician' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'physician' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign In' }));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getByRole('link').textContent).toMatch(/^Demo accounts sign in with the demo section below/);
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
