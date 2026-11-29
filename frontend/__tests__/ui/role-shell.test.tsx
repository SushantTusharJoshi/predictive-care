import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import { PageContainer } from '../../components/ui';
import ApprovalsPage from '../../app/approvals/page';
import PrescriptionsPage from '../../app/prescriptions/page';
import AdminInvitesPage from '../../app/admin/invites/page';
import AlertsPage from '../../app/alerts/page';
import { resetMe } from '../../lib/session';
import { calls, meFor, signIn, stubFetch } from '../helpers/portal';
import { expectNoAxeViolations } from '../helpers/axe';

// Rules 37 and 39: the role indicator and the de-identified banner in the header, and the shared denied state a
// role sees when it opens a page it cannot use (never a blank page, a 404 or a silent redirect).

const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: push }),
  usePathname: () => '/approvals',
  useSearchParams: () => new URLSearchParams(),
}));

beforeEach(() => { resetMe(); localStorage.clear(); push.mockReset(); document.documentElement.removeAttribute('data-deidentified'); });

describe('role indicator and de-identified banner', () => {
  it('shows who is signed in and the role outside the folding phone menu', async () => {
    signIn('nurse');
    stubFetch({ '/auth/me': meFor('nurse', 'rn.williams') });
    render(<><Nav /><PageContainer><h1>My patients</h1></PageContainer></>);
    const who = await screen.findByTestId('role-indicator');
    await waitFor(() => expect(who.textContent).toBe('Signed in as Demo nurseNurse'));
    expect(document.getElementById('nav-menu')!.contains(who)).toBe(false);
    // the banner is in the HTML for every role but shown (by CSS) only under <html data-deidentified>
    expect(document.documentElement.hasAttribute('data-deidentified')).toBe(false);
  });

  it('shows the stored role before GET /auth/me answers, so the header does not jump', () => {
    signIn('pharmacist');
    localStorage.setItem('name', 'Demo pharmacist');
    stubFetch({});
    render(<Nav />);
    expect(screen.getByTestId('header-role').textContent).toBe('Pharmacist');
  });

  it('gives the de-identified role a persistent banner in the header', async () => {
    signIn('admin');
    stubFetch({ '/auth/me': meFor('admin') });
    const { container } = render(<><Nav /><PageContainer><h1>Overview</h1></PageContainer></>);
    await waitFor(() => expect(screen.getByTestId('header-role').textContent).toBe('Admin'));
    expect(document.documentElement.hasAttribute('data-deidentified')).toBe(true);
    const banner = screen.getByTestId('deidentified-banner');
    expect(banner.textContent).toContain('De-identified view.');
    expect(within(screen.getByRole('banner')).getByTestId('deidentified-banner')).toBe(banner);
    await expectNoAxeViolations(container);
  });
});

describe('denied state', () => {
  it('names the role, lists what it can use instead and links home, with no axe violations', async () => {
    signIn('pharmacist');
    stubFetch({ '/auth/me': meFor('pharmacist') });
    const { container } = render(<DeniedPage />);
    expect(screen.getByRole('heading', { level: 1, name: 'Not available for your role' })).toBeTruthy();
    const card = await screen.findByRole('region', { name: 'What you can do instead' });
    await waitFor(() => expect(within(card).getByRole('link', { name: 'Prescriptions' })).toBeTruthy());
    expect(within(card).getByRole('link', { name: 'Go to your home page' }).getAttribute('href')).toBe('/portal/pharmacy');
    expect(screen.getByText('You are signed in as Pharmacist.', { exact: false })).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('approvals: the admin gets the denied state pointing to Oversight, and no queue is fetched', async () => {
    signIn('admin');
    const fetchMock = stubFetch({ '/auth/me': meFor('admin') });
    render(<ApprovalsPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Not available for your role' })).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Review follow-up decisions in Oversight' }).getAttribute('href')).toBe('/oversight');
    expect(screen.queryByRole('button', { name: /approve/i })).toBeNull();
    await waitFor(() => expect(calls(fetchMock).length).toBeGreaterThan(0));
    expect(calls(fetchMock).map(c => c.path).filter(p => p !== '/auth/me')).toEqual([]);
    expect(push).not.toHaveBeenCalled();
  });

  it('prescriptions and staff invites: other roles see the denied state, not a redirect', async () => {
    signIn('patient');
    stubFetch({ '/auth/me': meFor('patient', 'patient1') });
    const { unmount } = render(<PrescriptionsPage />);
    expect(await screen.findByTestId('role-denied')).toBeTruthy();
    expect(screen.queryByLabelText('Prescription image')).toBeNull();
    unmount();

    render(<AdminInvitesPage />);
    expect(await screen.findByTestId('role-denied')).toBeTruthy();
    expect(push).not.toHaveBeenCalled();
  });
});

describe('pages without a role check of their own', () => {
  it('alerts: a pharmacist gets the denied state and nothing but the account is fetched', async () => {
    signIn('pharmacist');
    const fetchMock = stubFetch({ '/auth/me': meFor('pharmacist'), '/patients': { patients: [] } });
    render(<AlertsPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Not available for your role' })).toBeTruthy();
    expect(calls(fetchMock).map(c => c.path)).toEqual(['/auth/me']);
  });

  it('alerts: a nurse gets the page', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({ '/auth/me': meFor('nurse'), '/patients': { patients: [] } });
    render(<AlertsPage />);
    await waitFor(() => expect(calls(fetchMock).map(c => c.path)).toContain('/patients'));
    expect(screen.queryByTestId('role-denied')).toBeNull();
  });
});

describe('de-identified mark before first paint', () => {
  it('the head script marks <html> only for a signed-in admin', async () => {
    const { DEID_INIT_SCRIPT } = await import('../../components/Nav');
    for (const [role, token, want] of [['admin', 't', true], ['nurse', 't', false], ['admin', null, false]] as const) {
      document.documentElement.removeAttribute('data-deidentified');
      localStorage.clear();
      if (token) localStorage.setItem('token', token);
      localStorage.setItem('role', role);
      new Function(DEID_INIT_SCRIPT)();
      expect(document.documentElement.hasAttribute('data-deidentified')).toBe(want);
    }
  });
});

// Every route (each app/**/page.tsx) and the title its own layout.tsx or page.tsx metadata gives it.
function routeTitles(): Record<string, string> {
  const app = resolve(__dirname, '../../app');
  const out: Record<string, string> = {};
  const walk = (dir: string) => {
    for (const name of readdirSync(dir)) {
      const full = join(dir, name);
      if (statSync(full).isDirectory()) walk(full);
    }
    if (!readdirSync(dir).includes('page.tsx')) return;
    const route = '/' + dir.slice(app.length + 1);
    const own = ['page.tsx', 'layout.tsx'].map(f => join(dir, f)).filter(f => {
      try { return statSync(f).isFile(); } catch { return false; }
    }).map(f => readFileSync(f, 'utf8').match(/title: '([^']+)'/)?.[1]).find(Boolean);
    out[route === '/' ? '/' : route] = own || '';
  };
  walk(app);
  return out;
}

describe('route titles', () => {
  it('gives every route its own title, and the patient record a title that names no patient', () => {
    const titles = routeTitles();
    expect(Object.keys(titles).length).toBeGreaterThanOrEqual(24);
    for (const [route, title] of Object.entries(titles)) expect(title, route).toMatch(/ \| PredictiveCare$/);
    expect(new Set(Object.values(titles)).size).toBe(Object.keys(titles).length);
    expect(titles['/patient/[id]']).toBe('Patient record | PredictiveCare');
  });
});
