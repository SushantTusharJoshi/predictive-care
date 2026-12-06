import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import CaregiverAccess from '../components/portal/CaregiverAccess';
import CaregiverHome, { ENDED } from '../components/portal/CaregiverHome';
import CaregiverPortalPage from '../app/portal/caregiver/page';
import { AcceptCaregiverForm } from '../app/caregiver/accept/AcceptForm';
import { homeFor, navItems, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// FR-3.3.5 caregiver portal: the patient invites and removes caregivers on its home; a caregiver reads only the
// summary (reminders, adherence rates, approved visits) of the people who invited it.

const PID = '00000000-0000-4000-8000-0000000000c1';
const LINKS = [
  { id: 'l-1', email: 'family.member@example.org', status: 'active', created_at: '2026-12-01T10:00:00+00:00',
    expires_at: '2026-12-04T10:00:00+00:00', accepted_at: '2026-12-01T11:00:00+00:00', revoked_at: null },
  { id: 'l-2', email: 'old.friend@example.org', status: 'revoked', created_at: '2026-11-01T10:00:00+00:00',
    expires_at: '2026-11-04T10:00:00+00:00', accepted_at: null, revoked_at: '2026-11-02T10:00:00+00:00' },
];
const SUMMARY = {
  patient_id: PID,
  reminders: [{ medication_name: 'metformin', time: '08:00' }, { medication_name: 'metformin', time: '20:00' }],
  adherence: { as_of: '2026-12-03', rate_7d: 71.4, rate_30d: 80, rate_90d: 66.7,
    by_medication: [{ medication_name: 'metformin', rate_30d: 80 }] },
  upcoming_visits: [{ visit_type: 'primary_care', window_start: '2026-12-07', window_end: '2026-12-14',
    visit_date: null, status: 'approved' }],
};

function failingFetch(status: number, path: string, routes: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const p = new URL(String(input)).pathname;
    if (p === path) return new Response(JSON.stringify({ detail: 'no' }), { status });
    if (!(p in routes)) return new Response('not found', { status: 404 });
    return new Response(JSON.stringify(routes[p]), { status: 200 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

beforeEach(() => resetMe());

describe('patient: people who can see my reminders', () => {
  it('lists the links and offers removal only for open ones', async () => {
    signIn('patient');
    stubFetch({ '/patients/me/caregivers': { caregivers: LINKS, can_manage: true } });
    render(<CaregiverAccess />);
    const list = await screen.findByRole('list', { name: 'Caregivers' });
    expect(within(list).getByText('family.member@example.org')).toBeTruthy();
    expect(within(list).getByText('Can see your reminders')).toBeTruthy();
    expect(within(list).getByText('Access removed')).toBeTruthy();
    expect(screen.getAllByRole('button', { name: /^Remove access for/ }).map(b => b.getAttribute('aria-label')))
      .toEqual(['Remove access for family.member@example.org']);
  });

  it('shows a link the caregiver ended as ended by the caregiver, with the date, and offers nothing to remove', async () => {
    signIn('patient');
    const ended = { id: 'l-3', email: 'cousin@example.org', status: 'revoked', created_at: '2026-11-20T10:00:00+00:00',
      expires_at: '2026-11-23T10:00:00+00:00', accepted_at: '2026-11-20T12:00:00+00:00',
      revoked_at: '2026-12-05T18:30:00+00:00', revoked_by: 'caregiver' };
    const removed = { ...LINKS[1], revoked_by: 'patient' };
    stubFetch({ '/patients/me/caregivers': { caregivers: [ended, removed], can_manage: true } });
    const { container } = render(<CaregiverAccess />);
    const list = await screen.findByRole('list', { name: 'Caregivers' });
    const rows = within(list).getAllByRole('listitem');
    expect(within(rows[0]).getByText('Ended by the caregiver')).toBeTruthy();
    expect(rows[0].textContent).toContain('Ended by the caregiver on Dec 5, 2026');
    expect(within(rows[1]).getByText('Access removed')).toBeTruthy();
    expect(within(rows[0]).queryByText('Access removed')).toBeNull();
    expect(screen.queryByRole('button', { name: /^Remove access for/ })).toBeNull();
    await expectNoAxeViolations(container);
  });

  it('sends an invitation with the typed address', async () => {
    signIn('patient');
    const fetchMock = stubFetch({
      '/patients/me/caregivers': (init?: RequestInit) => (init?.method === 'POST'
        ? { status: 'accepted', message: 'If this address can be invited, an invitation is on its way.' }
        : { caregivers: [], can_manage: true }),
    });
    render(<CaregiverAccess />);
    await screen.findByText('No caregivers yet.');
    fireEvent.change(screen.getByLabelText("Caregiver's email address", { exact: false }),
      { target: { value: ' family.member@example.org ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    await screen.findByText(/an invitation is on its way/);
    expect(calls(fetchMock).filter(c => c.method === 'POST'))
      .toEqual([{ path: '/patients/me/caregivers', method: 'POST', body: { email: 'family.member@example.org' } }]);
  });

  it('checks the address before sending', async () => {
    signIn('patient');
    const fetchMock = stubFetch({ '/patients/me/caregivers': { caregivers: [], can_manage: true } });
    render(<CaregiverAccess />);
    await screen.findByText('No caregivers yet.');
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect((await screen.findByRole('alert')).textContent).toContain('valid email address');
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([]);
  });

  it('removes access after the confirmation', async () => {
    signIn('patient');
    const fetchMock = stubFetch({
      '/patients/me/caregivers': { caregivers: LINKS, can_manage: true },
      '/patients/me/caregivers/l-1/revoke': { status: 'revoked', id: 'l-1' },
    });
    render(<CaregiverAccess />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove access for family.member@example.org' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(calls(fetchMock).some(c => c.path.endsWith('/revoke'))).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove access' }));
    await waitFor(() => expect(calls(fetchMock).filter(c => c.method === 'POST'))
      .toEqual([{ path: '/patients/me/caregivers/l-1/revoke', method: 'POST', body: undefined }]));
  });

  it('a shared demo patient sees its caregivers but no invite or remove controls', async () => {
    signIn('patient');
    stubFetch({ '/patients/me/caregivers': { caregivers: [{ ...LINKS[0], email: 'c***@example.test' }], can_manage: false } });
    render(<CaregiverAccess />);
    await screen.findByText('c***@example.test');
    expect(screen.queryByRole('form', { name: 'Invite a caregiver' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Remove access/ })).toBeNull();
    expect(screen.getByText(/shared demo account/)).toBeTruthy();
  });
});

describe('caregiver page', () => {
  it('shows reminders, adherence rates and approved visits, and nothing about risk', async () => {
    signIn('caregiver');
    const fetchMock = stubFetch({
      '/patients/me/caregiving': { patients: [{ link_id: 'l-1', patient_id: PID, first_name: 'Ana' }] },
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
    });
    const { container } = render(<CaregiverHome />);
    const reminders = await screen.findByRole('list', { name: 'Upcoming reminders' });
    expect(within(reminders).getAllByRole('listitem').map(li => li.textContent))
      .toEqual(['8:00 AM Metformin', '8:00 PM Metformin']);
    expect(screen.getByText('71.4%')).toBeTruthy();
    expect(screen.getByText('80% in the last 30 days')).toBeTruthy();
    expect(screen.getByText('Between 2026-12-07 and 2026-12-14, date not booked yet')).toBeTruthy();
    expect(screen.getByText(/What Ana shared with you/)).toBeTruthy();
    expect(calls(fetchMock).map(c => c.path)).toEqual(['/patients/me/caregiving', `/patients/${PID}/caregiver-summary`]);
    expect(container.textContent).not.toMatch(/risk|trust|diagnos|prescription/i);
    await expectNoAxeViolations(container);
  });

  it('says access ended when the patient removed it (403)', async () => {
    signIn('caregiver');
    failingFetch(403, `/patients/${PID}/caregiver-summary`,
      { '/patients/me/caregiving': { patients: [{ link_id: 'l-1', patient_id: PID, first_name: 'Ana' }] } });
    render(<CaregiverHome />);
    expect((await screen.findByText(ENDED))).toBeTruthy();
  });

  it('says so when nobody shared anything', async () => {
    signIn('caregiver');
    stubFetch({ '/patients/me/caregiving': { patients: [] } });
    render(<CaregiverHome />);
    await screen.findByText('No one has shared their reminders with you.');
  });

  it('is the caregiver role home, with its own nav item only', async () => {
    expect(homeFor('caregiver')).toBe('/portal/caregiver');
    expect(roleLabel('caregiver')).toBe('Family caregiver');
    expect(navItems(meFor('caregiver')).map(i => i.href)).toEqual(['/portal/caregiver']);
    signIn('caregiver');
    stubFetch({ '/auth/me': meFor('caregiver', 'caregiver1'), '/patients/me/caregiving': { patients: [] } });
    render(<CaregiverPortalPage />);
    await screen.findByText('No one has shared their reminders with you.');
  });

  it('other roles get the denied state, not the caregiver page', async () => {
    signIn('patient');
    const fetchMock = stubFetch({ '/auth/me': meFor('patient', 'patient1') });
    render(<CaregiverPortalPage />);
    await waitFor(() => expect(calls(fetchMock).map(c => c.path)).toEqual(['/auth/me']));
    expect(screen.queryByText(/shared with you/)).toBeNull();
  });
});

describe('caregiver invitation accept page', () => {
  const TOKEN = 'tok_0123456789abcdefghijklmnop';
  const PASSWORD = 'a long caregiver password';

  function fill(password: string, repeat = password) {
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: password } });
    fireEvent.change(screen.getByLabelText('Repeat the password'), { target: { value: repeat } });
  }

  it('sends nothing until the button is pressed, then confirms the link', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(
      { status: 'created', username: 'family.member@example.org' }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    render(<AcceptCaregiverForm token={TOKEN} />);
    fill(PASSWORD);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Accept invitation' }));
    expect((await screen.findByTestId('caregiver-username')).textContent).toBe('family.member@example.org');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/auth\/caregiver-invites\/accept$/);
    expect(JSON.parse(init.body as string)).toEqual({ token: TOKEN, password: PASSWORD });
  });

  it('asks an existing caregiver for its account password', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ status: 'wrong_password',
      message: "This address already has a caregiver account. Enter that account's password to add this patient." }),
    { status: 400 })));
    render(<AcceptCaregiverForm token={TOKEN} />);
    fill(PASSWORD);
    fireEvent.click(screen.getByRole('button', { name: 'Accept invitation' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('already has a caregiver account'));
  });

  it('refuses a short password without calling the API', () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    render(<AcceptCaregiverForm token={TOKEN} />);
    fill('elevenchars');
    fireEvent.submit(screen.getByRole('form', { name: 'Accept caregiver invitation' }));
    expect(screen.getByRole('alert').textContent).toContain('at least 12 characters');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
