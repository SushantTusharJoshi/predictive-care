import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import OversightPage from '../app/oversight/page';

// PC-F5: the admin Oversight page with the API mocked: MRN-only rows, reason categories (never the text),
// the flag action, and the open flags list.

vi.mock('../components/Nav', () => ({ default: () => null }));

const against = {
  recommendation_id: 'rec-1', mrn: 'PC-0000001', prediction_type: 'er_visit_30d', predicted_probability: 0.8,
  threshold: 0.4, visit_type: 'urgent_clinic', status: 'rejected', decided_by: 'dr.lee',
  decided_at: '2026-11-27T10:00:00', reason_category: 'patient_preference', created_at: '2026-11-20',
  days_pending: null, flagged_for_review: false,
};
const overdue = {
  ...against, recommendation_id: 'rec-2', mrn: 'PC-0000002', status: 'pending', decided_by: null,
  decided_at: null, reason_category: null, days_pending: 4.5, flagged_for_review: true,
};
const flag = {
  flag_id: 7, recommendation_id: 'rec-2', mrn: 'PC-0000002', prediction_type: 'er_visit_30d',
  recommendation_status: 'pending', flagged_by: 'admin', reason: 'pending too long', created_at: '2026-11-28T08:00:00',
};

function mockApi() {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    const body = path === '/oversight'
      ? { against_model: [against], overdue: [overdue], flags: [flag], overdue_days: 3, can_flag: true,
          reason_categories: ['clinical_judgement', 'patient_preference', 'already_scheduled', 'other'] }
      : { flag_id: 8, status: 'flagged' };
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function signIn(role: string) {
  localStorage.setItem('token', 't');
  localStorage.setItem('role', role);
}

describe('oversight page', () => {
  it('lists decisions against the model, overdue high-risk items and open flags by MRN', async () => {
    signIn('admin');
    mockApi();
    render(<OversightPage />);
    const againstSection = await screen.findByRole('region', { name: /decisions against the model/i });
    expect(within(againstSection).getByText('PC-0000001')).toBeTruthy();
    expect(within(againstSection).getByText('patient preference')).toBeTruthy();
    expect(within(againstSection).getByText('80.0% / 40.0%')).toBeTruthy();
    const overdueSection = screen.getByRole('region', { name: /pending more than 3 days/i });
    expect(within(overdueSection).getByText('4.5')).toBeTruthy();
    expect(within(overdueSection).getByText('Flagged')).toBeTruthy();
    const flags = screen.getByRole('region', { name: /open flags/i });
    expect(within(flags).getByText('pending too long')).toBeTruthy();
    // no approve or reject for the admin, and no free-text reason column
    expect(screen.queryByRole('button', { name: /approve|reject/i })).toBeNull();
    expect(screen.queryByRole('columnheader', { name: 'Reason' })).toBeNull();
  });

  it('flags a decision for physician review with a note', async () => {
    signIn('admin');
    const fetchMock = mockApi();
    render(<OversightPage />);
    const section = await screen.findByRole('region', { name: /decisions against the model/i });
    fireEvent.click(within(section).getByRole('button', { name: 'Flag for physician review' }));
    const group = within(section).getByRole('group', { name: /Flag PC-0000001/ });
    fireEvent.click(within(group).getByRole('button', { name: 'Send flag' }));
    expect(within(group).getByRole('alert')).toBeTruthy();
    fireEvent.change(within(group).getByLabelText('Note for the physician'), { target: { value: 'please review this' } });
    fireEvent.click(within(group).getByRole('button', { name: 'Send flag' }));
    await waitFor(() => {
      const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!;
      expect(new URL(String(post[0])).pathname).toBe('/oversight/rec-1/flag');
      expect(JSON.parse(String(post[1]!.body))).toEqual({ reason: 'please review this' });
    });
  });

  it('does not load oversight for other roles, and shows the denied state instead', async () => {
    signIn('physician');
    const fetchMock = mockApi();
    render(<OversightPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Not available for your role' })).toBeTruthy();
    await new Promise(r => setTimeout(r, 20));
    // only the account (GET /auth/me, shared with the nav) is read, to list the pages the role can use
    const paths = fetchMock.mock.calls.map(([input]) => new URL(String(input)).pathname);
    expect(paths.filter(p => p !== '/auth/me')).toEqual([]);
  });
});
