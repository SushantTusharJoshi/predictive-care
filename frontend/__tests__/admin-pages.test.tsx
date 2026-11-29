import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import AdminPage from '../app/admin/page';
import { StaffInvites } from '../app/admin/invites/StaffInvites';
import CareTeamConfirmations from '../components/portal/CareTeamConfirmations';
import { expectNoAxeViolations } from './helpers/axe';
import { calls, meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// The admin pages after the redo: the demo admin sees why it cannot send invites instead of a 403, the audit log
// is a table whose filters live in the address (picked from lists, no free text), and the physician's
// care team confirmations panel (security review L-9).

const replace = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace, back: vi.fn(), prefetch: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/admin',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('../components/Nav', () => ({ default: () => null }));

beforeEach(() => replace.mockReset());

const INVITE = { id: 'i-1', email_masked: 'n***@clinic.example', role: 'nurse', status: 'pending',
  care_team_mrns: ['PC-0000001'], same_team_as: null, invited_by: 'admin', created_at: '2026-11-28T12:00:00+00:00',
  expires_at: '2026-11-30T12:00:00+00:00' };
const COPIED = { ...INVITE, id: 'i-2', status: 'accepted', care_team_mrns: [], same_team_as: 'dr.patel',
  team_confirmation: { pending: 2, confirmed: 1, declined: 0 } };

describe('staff invites for the demo admin', () => {
  it('explains that sending is off and leaves out the form and the revoke buttons', async () => {
    const fetchMock = stubFetch({ '/staff/invites': { invites: [INVITE, COPIED], can_send: false } });
    const { container } = render(<StaffInvites />);
    await screen.findByRole('table', { name: 'Invitations' });
    expect(screen.getByText('Sending invites is turned off for demo accounts')).toBeTruthy();
    expect(screen.queryByRole('form', { name: 'Invite staff' })).toBeNull();
    expect(screen.queryByRole('button', { name: /Send invitation|Revoke/ })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('2 waiting for a physician, 1 confirmed')).toBeTruthy();
    expect(calls(fetchMock).every(c => c.method === 'GET')).toBe(true);
    await expectNoAxeViolations(container);
  });

  it('turns a 403 on send into the same calm note, not an error', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const post = init?.method === 'POST';
      return new Response(JSON.stringify(post ? { detail: 'Your role is not authorized for this action' } : { invites: [] }),
        { status: post ? 403 : 200 });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<StaffInvites />);
    await screen.findByText('No invitations yet.');
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'a@clinic.example' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect(await screen.findByText('Sending invites is turned off for demo accounts')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Send invitation' })).toBeNull();
  });
});

describe('staff invite form errors', () => {
  it('stops an empty address with a summary that links to the field, sending nothing', async () => {
    const fetchMock = stubFetch({ '/staff/invites': { invites: [], can_send: true } });
    render(<StaffInvites />);
    await screen.findByText('No invitations yet.');
    const send = screen.getByRole('button', { name: 'Send invitation' });
    expect((send as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(send);
    const summary = await screen.findByRole('alert');
    expect(summary.textContent).toMatch(/^Error:/);
    expect(document.title).toMatch(/^Error:/);
    expect(within(summary).getByRole('link').getAttribute('href')).toBe('#invite-email');
    expect(screen.getByLabelText('Email address').getAttribute('aria-invalid')).toBe('true');
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);
  });
});

const EVENTS = [
  { timestamp: '2026-11-28T09:12:44', user: 'dr.patel', role: 'physician', action: 'view_patient', resource: 'PC-0000001',
    details: { outcome: 'allowed' } },
  { timestamp: '2026-11-28T09:10:02', user: 'admin', role: 'admin', action: 'flag_decision', resource: 'oversight', details: {} },
  { timestamp: '2026-11-28T08:58:31', user: 'ph.chen', role: 'pharmacist', action: 'list_patients', resource: 'patients',
    details: { rows_returned: 3 } },
];

describe('admin audit log', () => {
  it('opens from the address with its filters, shows a real table and writes filter changes back', async () => {
    signIn('admin');
    stubResizeObserver();
    stubFetch({ '/audit': { events: EVENTS }, '/models/metrics': {}, '/stats': { by_archetype: { good: 3, poor: 1 } } });
    window.history.pushState({}, '', '/admin?tab=audit&role=physician');
    const { container } = render(<AdminPage />);
    const table = await screen.findByRole('table', { name: 'Audit events' });
    expect(within(table).getAllByRole('columnheader').map(h => h.textContent))
      .toEqual(['Time', 'User', 'Role', 'Action', 'Resource', 'Details']);
    expect(within(table).getByText('dr.patel')).toBeTruthy();
    expect(within(table).queryByText('ph.chen')).toBeNull();
    expect(within(table).getByText('outcome: allowed')).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Audit log' }).getAttribute('aria-selected')).toBe('true');
    // filters are lists to pick from: there is no text box on the page
    expect(screen.queryByRole('textbox')).toBeNull();
    expect(screen.queryByRole('searchbox')).toBeNull();

    fireEvent.change(screen.getByLabelText('Action'), { target: { value: 'view_patient' } });
    expect(replace).toHaveBeenLastCalledWith('/admin?tab=audit&role=physician&action=view_patient', { scroll: false });
    fireEvent.change(screen.getByLabelText('Role'), { target: { value: 'pharmacist' } });
    expect(await screen.findByText('No events match these filters')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(replace).toHaveBeenLastCalledWith('/admin?tab=audit', { scroll: false });
    expect(within(screen.getByRole('table', { name: 'Audit events' })).getByText('ph.chen')).toBeTruthy();
    await expectNoAxeViolations(container);
    window.history.pushState({}, '', '/');
  });
});

const REQUEST = { invite_id: '11111111-1111-4111-8111-111111111111', staff: 'new.nurse@clinic.example', role: 'nurse',
  same_team_as: 'rn.williams', invited_by: 'it.admin', created_at: '2026-11-29T10:00:00+00:00',
  mrns: ['PC-0000001', 'PC-0000002'], patient_count: 2 };

describe('care team confirmations panel', () => {
  it('lets a physician confirm a copied care team after naming who and which patients', async () => {
    signIn('physician');
    const fetchMock = stubFetch({
      '/staff/care-team-requests': { requests: [REQUEST], can_decide: true },
      [`/staff/care-team-requests/${REQUEST.invite_id}/confirm`]: { status: 'confirmed', patient_count: 2 },
    });
    const { container } = render(<CareTeamConfirmations me={meFor('physician', 'dr.real')} />);
    const panel = await screen.findByRole('region', { name: 'Care team confirmations' });
    expect(within(panel).getByText('new.nurse@clinic.example')).toBeTruthy();
    expect(panel.textContent).toContain('MRN PC-0000001, PC-0000002');
    await expectNoAxeViolations(container);

    fireEvent.click(within(panel).getByRole('button', { name: 'Confirm access for new.nurse@clinic.example' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('2 patients');
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm access' }));
    expect(await screen.findByText('new.nurse@clinic.example can now see 2 of your patients.')).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.method === 'POST').map(c => c.path))
      .toEqual([`/staff/care-team-requests/${REQUEST.invite_id}/confirm`]);
  });

  it('shows a demo physician the requests without any decision buttons', async () => {
    signIn('physician');
    stubFetch({ '/staff/care-team-requests': { requests: [{ ...REQUEST, staff: 'n***@clinic.example' }], can_decide: false } });
    render(<CareTeamConfirmations me={meFor('physician')} />);
    const panel = await screen.findByRole('region', { name: 'Care team confirmations' });
    expect(within(panel).getByText('Confirming is turned off for demo accounts')).toBeTruthy();
    expect(within(panel).queryByRole('button')).toBeNull();
  });

  it('renders nothing when nothing is waiting, and never asks for a nurse', async () => {
    signIn('physician');
    const fetchMock = stubFetch({ '/staff/care-team-requests': { requests: [], can_decide: true } });
    const { container } = render(<CareTeamConfirmations me={meFor('physician')} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(container.textContent).toBe('');

    const nurseFetch = stubFetch({});
    const nurse = render(<CareTeamConfirmations me={meFor('nurse')} />);
    await new Promise(r => setTimeout(r, 20));
    expect(nurseFetch).not.toHaveBeenCalled();
    expect(nurse.container.textContent).toBe('');
  });
});
