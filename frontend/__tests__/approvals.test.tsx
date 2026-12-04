import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import ApprovalsPage from '../app/approvals/page';

// PC-F5: the approval queue per role, with the API mocked. Physicians see risk and flags and decide with a
// reason category and text; the coordinator sees no clinical columns and only books approved visits.

vi.mock('../components/Nav', () => ({ default: () => null }));

const CATEGORIES = ['clinical_judgement', 'patient_preference', 'already_scheduled', 'other'];
const VISITS = ['urgent_clinic', 'primary_care', 'telehealth_checkin', 'pharmacist_med_review', 'home_nurse_visit', 'follow_up'];

const flagged = {
  recommendation_id: 'rec-1', patient_id: 'p-1', mrn: 'PC-0000001', patient_name: 'Ana Lopez',
  prediction_type: 'er_visit_30d', predicted_probability: 0.82, risk_band: 'high', threshold: 0.4,
  visit_type: 'urgent_clinic', window_start: '2026-11-28', window_end: '2026-11-30', status: 'rejected',
  created_at: '2026-11-27', decided_by: 'physician', reason_category: 'patient_preference',
  reason: 'declined on the phone', flag: { flag_id: 7, reason: 'please look again', flagged_at: '2026-11-28' },
};
const pending = {
  ...flagged, recommendation_id: 'rec-2', patient_id: 'p-2', mrn: 'PC-0000002', patient_name: 'Ben Okafor',
  predicted_probability: 0.12, risk_band: 'low', status: 'pending', decided_by: null, reason_category: null,
  reason: null, flag: null,
};

function physicianQueue() {
  return { items: [flagged, pending], count: 2, clinical: true, can_decide: true, can_schedule: false,
           flags_visible: true, flagged_count: 1, reason_categories: CATEGORIES, visit_types: VISITS };
}

function coordinatorQueue() {
  const strip = ({ prediction_type, predicted_probability, risk_band, threshold, reason, flag, ...rest }: any) => rest;
  return { items: [{ ...strip(flagged), status: 'approved' }, strip(pending)], count: 2, clinical: false,
           can_decide: false, can_schedule: true, flags_visible: false, flagged_count: 0,
           reason_categories: CATEGORIES, visit_types: VISITS };
}

function mockApi(queue: () => object) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const body = url.pathname === '/approvals/queue' ? queue() : { status: 'ok', resolved_flags: 0 };
    return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function signIn(role: string) {
  localStorage.setItem('token', 't');
  localStorage.setItem('role', role);
}

const posts = (fetchMock: ReturnType<typeof mockApi>) => fetchMock.mock.calls
  .filter(([, init]) => init?.method === 'POST')
  .map(([input, init]) => ({ path: new URL(String(input)).pathname, body: init?.body ? JSON.parse(String(init.body)) : null }));

const queueCalls = (fetchMock: ReturnType<typeof mockApi>) => fetchMock.mock.calls
  .map(([input]) => new URL(String(input))).filter(u => u.pathname === '/approvals/queue');

describe('approvals page for a physician', () => {
  it('shows risk columns and highlights the flagged recommendation with the oversight note', async () => {
    signIn('physician');
    mockApi(physicianQueue);
    render(<ApprovalsPage />);
    const row = (await screen.findByText('Ana Lopez')).closest('tr')!;
    expect(row.getAttribute('data-flagged')).toBe('true');
    expect(within(row).getByText(/Flagged for review: please look again/)).toBeTruthy();
    expect(within(row).getByText('declined on the phone')).toBeTruthy();
    expect(screen.getByRole('columnheader', { name: 'Risk' })).toBeTruthy();
    expect(screen.getByText(/1 recommendation flagged for your review/)).toBeTruthy();
    expect(screen.getByText('Ben Okafor').closest('tr')!.getAttribute('data-flagged')).toBeNull();
  });

  it('requires a reason category and text to reject, then sends both', async () => {
    signIn('physician');
    const fetchMock = mockApi(physicianQueue);
    render(<ApprovalsPage />);
    const row = (await screen.findByText('Ben Okafor')).closest('tr')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Reject' }));
    const form = within(row).getByRole('group', { name: /Reject recommendation for Ben Okafor/ });

    fireEvent.click(within(form).getByRole('button', { name: 'Confirm reject' }));
    expect(within(form).getByRole('alert').textContent).toMatch(/reason category/);
    expect(posts(fetchMock)).toEqual([]);

    fireEvent.change(within(form).getByLabelText('Reason category'), { target: { value: 'clinical_judgement' } });
    fireEvent.change(within(form).getByLabelText('Reason'), { target: { value: 'seen in clinic yesterday' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Confirm reject' }));

    await waitFor(() => expect(posts(fetchMock)).toEqual([{ path: '/approvals/rec-2/decision', body: {
      action: 'rejected', reason_category: 'clinical_judgement', reason: 'seen in clinic yesterday',
      // research seed (reliance): the row was on screen, the explanation was not opened (lib/reliance.ts)
      rationale_viewed: false, decision_seconds: expect.any(Number) } }]));
  });

  it('approves without a reason after a confirm that names the patient and visit, and can mark a flag reviewed', async () => {
    signIn('physician');
    const fetchMock = mockApi(physicianQueue);
    render(<ApprovalsPage />);
    const row = (await screen.findByText('Ben Okafor')).closest('tr')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Approve' }));
    // rule 26: an approval is irreversible, so it asks first with the patient and the visit named
    const dialog = screen.getByRole('alertdialog', { name: 'Approve this follow-up?' });
    expect(dialog.textContent).toContain('Urgent clinic visit for Ben Okafor (MRN PC-0000002)');
    expect(posts(fetchMock)).toEqual([]);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve visit for Ben Okafor' }));
    await waitFor(() => expect(posts(fetchMock)[0]).toEqual({ path: '/approvals/rec-2/decision', body: { action: 'approved',
      rationale_viewed: false, decision_seconds: expect.any(Number) } }));
    const flaggedRow = screen.getByText('Ana Lopez').closest('tr')!;
    fireEvent.click(within(flaggedRow).getByRole('button', { name: 'Mark reviewed' }));
    await waitFor(() => expect(posts(fetchMock).map(p => p.path)).toContain('/approvals/flags/7/resolve'));
  });

  it('sends each filter to the queue', async () => {
    signIn('physician');
    const fetchMock = mockApi(physicianQueue);
    render(<ApprovalsPage />);
    await screen.findByText('Ana Lopez');
    expect(queueCalls(fetchMock)[0].searchParams.get('status')).toBe('pending');
    fireEvent.change(screen.getByLabelText('Visit type'), { target: { value: 'home_nurse_visit' } });
    fireEvent.change(screen.getByLabelText('Prediction type'), { target: { value: 'care_need_30d' } });
    fireEvent.change(screen.getByLabelText('Risk band'), { target: { value: 'high' } });
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'decided' } });
    fireEvent.click(screen.getByLabelText('Flagged for my review only'));
    await waitFor(() => {
      const last = queueCalls(fetchMock).at(-1)!.searchParams;
      expect(Object.fromEntries(last)).toEqual({ status: 'decided', visit_type: 'home_nurse_visit',
        prediction_type: 'care_need_30d', risk_band: 'high', flagged: 'true' });
    });
  });
});

describe('approvals page for a coordinator', () => {
  it('has no clinical columns or decision buttons, and books an approved visit', async () => {
    signIn('coordinator');
    const fetchMock = mockApi(coordinatorQueue);
    render(<ApprovalsPage />);
    const row = (await screen.findByText('Ana Lopez')).closest('tr')!;
    const headers = screen.getAllByRole('columnheader').map(h => h.textContent);
    expect(headers).not.toContain('Risk');
    expect(headers).not.toContain('Prediction');
    expect(screen.queryByLabelText('Risk band')).toBeNull();
    expect(screen.queryByLabelText('Prediction type')).toBeNull();
    expect(screen.queryByRole('button', { name: /Approve|Reject|Modify/ })).toBeNull();
    expect(screen.queryByText(/%/)).toBeNull();
    expect(screen.queryByText('declined on the phone')).toBeNull();
    expect(within(row).getByText('patient preference')).toBeTruthy();
    // the pending one cannot be booked yet
    expect(within(screen.getByText('Ben Okafor').closest('tr')!).queryByRole('button', { name: 'Schedule' })).toBeNull();

    fireEvent.change(within(row).getByLabelText('Visit date for Ana Lopez'), { target: { value: '2026-12-02' } });
    fireEvent.click(within(row).getByRole('button', { name: 'Schedule' }));
    await waitFor(() => expect(posts(fetchMock)).toEqual([{ path: '/schedule/rec-1/visit-date', body: { visit_date: '2026-12-02' } }]));
  });
});
