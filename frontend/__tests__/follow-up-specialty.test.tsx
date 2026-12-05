import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import ApprovalsPage from '../app/approvals/page';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubResizeObserver } from './helpers/portal';

// FR-3.3.2: a "Suggest follow-up" button on each risk card posts that card's target and creates a pending
// recommendation only (nothing is booked); the reply's specialty from the diagnoses is shown, and the Approvals
// page shows it on the row.

vi.mock('../components/Nav', () => ({ default: () => null }));

const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: {
    er_visit_30d: { probability: 0.0078, risk_level: 'low', calibrated: true, threshold: 0.077, flagged: false,
      top_features: [] },
    care_need_90d: { probability: 0.8025, risk_level: 'high', calibrated: true, threshold: 0.5, flagged: true,
      top_features: [] },
  },
};
const REPLY = { recommendation_id: 'r1', status: 'pending', prediction_type: 'care_need_90d', visit_type: 'primary_care',
  window_start: '2026-12-11', window_end: '2027-01-03', specialty: 'cardiology', specialty_from: 'heart_failure' };

type Reply = { status: number; body: unknown };
function stub(me: object, followUp: Reply, detail: object) {
  const routes: Record<string, Reply> = {
    '/auth/me': { status: 200, body: me }, '/patients/pt-1': { status: 200, body: detail },
    '/patients/pt-1/schedule-recommendation': followUp,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const r = routes[new URL(String(input)).pathname];
    if (!r) return new Response('not found', { status: 404 });
    return new Response(JSON.stringify(r.body), { status: r.status, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

async function open(role: string, followUp: Reply = { status: 200, body: REPLY }, detail: object = DETAIL,
  me: object = meFor(role)) {
  signIn(role);
  stubResizeObserver();
  const fetchMock = stub(me, followUp, detail);
  let utils: ReturnType<typeof render>;
  await act(async () => {
    utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
  fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
  return { fetchMock, ...utils! };
}

const followUpPosts = (fetchMock: ReturnType<typeof vi.fn>) => fetchMock.mock.calls
  .filter(([u, i]) => new URL(String(u)).pathname === '/patients/pt-1/schedule-recommendation'
    && (i as RequestInit)?.method === 'POST')
  .map(([, i]) => (i as RequestInit).body ? JSON.parse(String((i as RequestInit).body)) : null);

beforeEach(() => resetMe());
afterEach(() => resetMe());

describe('Suggest follow-up per target (FR-3.3.2)', () => {
  it('posts the card\'s own target and shows the pending result with the specialty', async () => {
    const { fetchMock, container } = await open('physician');
    const button = screen.getByRole('button', { name: 'Suggest follow-up for Care need within 90 days' });
    expect(screen.getByRole('button', { name: 'Suggest follow-up for ER visit within 30 days' })).toBeTruthy();
    fireEvent.click(button);
    const done = await screen.findByText(/^Suggested: Primary care, cardiology \(from heart failure\)/);
    expect(done.textContent).toContain('pending clinician approval on the Approvals page; nothing is booked');
    expect(followUpPosts(fetchMock)).toEqual([{ prediction_type: 'care_need_90d' }]);
    // one suggestion per page load: no duplicate pending recommendation from a second click
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(button);
    expect(followUpPosts(fetchMock)).toHaveLength(1);
  });

  it('has no axe violations on a one-target page with the result shown', async () => {
    // one target: two or more cards already repeat the "Rate this score" landmark name on main (not this change)
    const one = { ...DETAIL, predictions: { er_visit_30d: DETAIL.predictions.er_visit_30d } };
    const { container } = await open('physician', { status: 200, body: REPLY }, one);
    fireEvent.click(screen.getByRole('button', { name: 'Suggest follow-up for ER visit within 30 days' }));
    await screen.findByText(/^Suggested:/);
    await expectNoAxeViolations(container);
  });

  it('says so when the server refuses', async () => {
    await open('physician', { status: 403, body: { detail: 'no' } });
    fireEvent.click(screen.getByRole('button', { name: 'Suggest follow-up for ER visit within 30 days' }));
    expect(await screen.findByText('Your role cannot suggest a follow-up for this patient.')).toBeTruthy();
  });

  it('is not shown without create_recommendations', async () => {
    const base = meFor('physician');
    const me = { ...base, permissions: base.permissions.filter(p => p !== 'create_recommendations') };
    await open('physician', { status: 200, body: REPLY }, DETAIL, me);
    await screen.findAllByText('Rate this score');
    expect(screen.queryByRole('button', { name: /^Suggest follow-up for/ })).toBeNull();
  });
});

describe('Approvals page specialty (FR-3.3.2)', () => {
  it('shows the specialty on a row that has one', async () => {
    localStorage.setItem('token', 't');
    localStorage.setItem('role', 'physician');
    const row = (s: string | null, id: string, name: string) => ({
      recommendation_id: id, patient_id: id, mrn: 'PC-0000001', patient_name: name, prediction_type: 'er_visit_30d',
      predicted_probability: 0.2, risk_band: 'low', threshold: 0.4, visit_type: 'primary_care',
      window_start: '2026-12-11', window_end: '2026-12-18', status: 'pending', created_at: '2026-12-04',
      specialty: s, flag: null });
    const queue = { items: [row('pulmonology', 'r1', 'Ana Lopez'), row(null, 'r2', 'Ben Okafor')], count: 2,
      clinical: true, can_decide: true, can_schedule: false, flags_visible: true, flagged_count: 0,
      reason_categories: ['other'], visit_types: ['primary_care'] };
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(queue), {
      status: 200, headers: { 'Content-Type': 'application/json' } })));
    render(<ApprovalsPage />);
    const withSpecialty = (await screen.findByText('Ana Lopez')).closest('tr')!;
    expect(within(withSpecialty).getByText('Specialty: Pulmonology')).toBeTruthy();
    expect(within(screen.getByText('Ben Okafor').closest('tr')!).queryByText(/Specialty/)).toBeNull();
  });
});
