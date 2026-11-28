import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AcceptInviteForm } from '../app/invite/accept/AcceptForm';
import { StaffInvites } from '../app/admin/invites/StaffInvites';

const TOKEN = 'tok_0123456789abcdefghijklmnop';
const PASSWORD = 'a long staff password';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function fill(password: string, repeat = password) {
  fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: password } });
  fireEvent.change(screen.getByLabelText('Repeat the password'), { target: { value: repeat } });
}

describe('invite accept page', () => {
  it('does not call the API until the button is pressed', async () => {
    const fetchMock = mockFetch(200, { status: 'created', username: 'new.nurse@clinic.example', role: 'nurse' });
    render(<AcceptInviteForm token={TOKEN} />);
    expect(fetchMock).not.toHaveBeenCalled();
    fill(PASSWORD);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    const status = await screen.findByRole('status');
    expect(status.textContent).toContain('nurse account is ready');
    expect(screen.getByTestId('invite-username').textContent).toBe('new.nurse@clinic.example');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/staff\/invites\/accept$/);
    expect(JSON.parse(init.body as string)).toEqual({ token: TOKEN, password: PASSWORD });
  });

  it('refuses a password under 12 characters without calling the API', () => {
    const fetchMock = mockFetch(200, {});
    render(<AcceptInviteForm token={TOKEN} />);
    fill('elevenchars');
    fireEvent.submit(screen.getByRole('form', { name: 'Accept invitation' }));
    expect(screen.getByRole('alert').textContent).toContain('at least 12 characters');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('refuses mismatched passwords', () => {
    const fetchMock = mockFetch(200, {});
    render(<AcceptInviteForm token={TOKEN} />);
    fill(PASSWORD, PASSWORD + 'x');
    fireEvent.submit(screen.getByRole('form', { name: 'Accept invitation' }));
    expect(screen.getByRole('alert').textContent).toContain('do not match');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the generic message for a used, revoked or expired invitation', async () => {
    mockFetch(400, { status: 'invalid_or_expired', message: 'This invitation is invalid or has expired. Ask your administrator for a new one.' });
    render(<AcceptInviteForm token={TOKEN} />);
    fill(PASSWORD);
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('invalid or has expired'));
  });

  it('asks for the emailed link when there is no token', () => {
    render(<AcceptInviteForm token="" />);
    expect(screen.getByRole('alert').textContent).toContain('invitation email');
  });
});

const INVITES = [
  { id: 'i-1', email_masked: 'n***@clinic.example', role: 'nurse', status: 'pending', care_team_mrns: ['PC-0000001'],
    same_team_as: null, invited_by: 'admin', created_at: '2026-11-28T12:00:00+00:00', expires_at: '2026-11-30T12:00:00+00:00' },
  { id: 'i-2', email_masked: 'd***@clinic.example', role: 'physician', status: 'accepted', care_team_mrns: [],
    same_team_as: 'dr.patel', invited_by: 'admin', created_at: '2026-11-27T12:00:00+00:00', expires_at: '2026-11-29T12:00:00+00:00' },
];

function routeFetch(handlers: Record<string, (init?: RequestInit) => [number, unknown]>) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method || 'GET'} ${new URL(url).pathname}`;
    const handler = handlers[key];
    const [status, body] = handler ? handler(init) : [404, { message: 'not found' }];
    return new Response(JSON.stringify(body), { status });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('admin invites page', () => {
  it('lists invitations with masked emails, status and MRNs, and revokes only pending ones', async () => {
    const fetchMock = routeFetch({
      'GET /staff/invites': () => [200, { invites: INVITES }],
      'POST /staff/invites/i-1/revoke': () => [200, { status: 'revoked', invite_id: 'i-1' }],
    });
    render(<StaffInvites />);
    const table = await screen.findByRole('table', { name: 'Invitations' });
    expect(table.textContent).toContain('n***@clinic.example');
    expect(table.textContent).toContain('PC-0000001');
    expect(table.textContent).toContain('same as dr.patel');
    expect(table.textContent).toContain('accepted');
    const revokes = screen.getAllByRole('button', { name: /Revoke invitation/ });
    expect(revokes).toHaveLength(1);
    fireEvent.click(revokes[0]);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) =>
      String(u).endsWith('/staff/invites/i-1/revoke') && (i as RequestInit)?.method === 'POST')).toBe(true));
  });

  it('sends the invite and shows the console-mode link on screen', async () => {
    let sent: any = null;
    routeFetch({
      'GET /staff/invites': () => [200, { invites: [] }],
      'POST /staff/invites': (init) => {
        sent = JSON.parse(init!.body as string);
        return [202, { status: 'accepted', message: 'If this address can be invited, an invitation is on its way.',
          invite_id: 'i-3', invite_link: 'http://localhost:3000/invite/accept?token=abc' }];
      },
    });
    render(<StaffInvites />);
    await screen.findByText('No invitations yet.');
    expect(screen.getAllByRole('option').map(o => o.textContent)).toEqual(['physician', 'nurse', 'pharmacist', 'coordinator']);
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'new.nurse@clinic.example' } });
    fireEvent.change(screen.getByLabelText('Role'), { target: { value: 'pharmacist' } });
    fireEvent.change(screen.getByLabelText(/Care-team patients by MRN/), { target: { value: 'PC-0000001, PC-0000002' } });
    fireEvent.change(screen.getByLabelText(/Same care team as/), { target: { value: 'ph.chen' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect((await screen.findByRole('status')).textContent).toContain('an invitation is on its way');
    expect(screen.getByTestId('invite-link').textContent).toBe('http://localhost:3000/invite/accept?token=abc');
    expect(sent).toEqual({ email: 'new.nurse@clinic.example', role: 'pharmacist',
      care_team_mrns: ['PC-0000001', 'PC-0000002'], same_team_as: 'ph.chen' });
  });

  it('shows the API message when an invite is refused', async () => {
    routeFetch({
      'GET /staff/invites': () => [200, { invites: [] }],
      'POST /staff/invites': () => [400, { status: 'invalid', message: 'unknown MRN: PC-9999999' }],
    });
    render(<StaffInvites />);
    await screen.findByText('No invitations yet.');
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'a@clinic.example' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send invitation' }));
    expect((await screen.findByRole('alert')).textContent).toContain('unknown MRN: PC-9999999');
  });
});
