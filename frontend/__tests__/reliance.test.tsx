import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import ApprovalsPage from '../app/approvals/page';
import { cardOpened, decisionSent, decisionTiming, rationaleViewed } from '../lib/reliance';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubResizeObserver } from './helpers/portal';

// Research seed (reliance): decisions carry rationale_viewed (the explanation was opened first) and
// decision_seconds (from the risk card or queue row opening to the decision), both optional.

vi.mock('../components/Nav', () => ({ default: () => null }));

beforeEach(() => { sessionStorage.clear(); resetMe(); });
afterEach(() => resetMe());

describe('lib/reliance', () => {
  it('measures from the first opening and records the explanation', () => {
    cardOpened('p1', 1_000);
    cardOpened('p1', 9_000);   // a second opening does not restart the clock
    expect(decisionTiming('p1', 43_040)).toEqual({ rationale_viewed: false, decision_seconds: 42 });
    rationaleViewed('p1', 20_000);
    expect(decisionTiming('p1', 43_040)).toEqual({ rationale_viewed: true, decision_seconds: 42 });
  });

  it('starts the clock when the explanation is the first thing opened', () => {
    rationaleViewed('p2', 5_000);
    expect(decisionTiming('p2', 15_000)).toEqual({ rationale_viewed: true, decision_seconds: 10 });
  });

  it('sends nothing for a card it never saw, and no seconds past the server limit', () => {
    expect(decisionTiming('unseen', 1_000)).toEqual({});
    expect(decisionTiming(undefined)).toEqual({});
    cardOpened('p3', 0);
    expect(decisionTiming('p3', 3_600_200)).toEqual({ rationale_viewed: false });
  });

  it('a sent decision starts the next measurement afresh', () => {
    cardOpened('p4', 0);
    rationaleViewed('p4', 1_000);
    decisionSent('p4');
    expect(decisionTiming('p4', 2_000)).toEqual({});
  });
});

const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: { er_visit_30d: { probability: 0.0078, risk_level: 'low', calibrated: true, threshold: 0.077,
    flagged: false, top_features: [] } },
};

function stubFetch(routes: Record<string, unknown>) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input)).pathname;
    if (!(path in routes)) return new Response('not found', { status: 404 });
    return new Response(JSON.stringify(routes[path]), { status: 200, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

const postBodies = (fetchMock: ReturnType<typeof vi.fn>, path: string) => fetchMock.mock.calls
  .filter(([u, i]) => new URL(String(u)).pathname === path && (i as RequestInit)?.method === 'POST')
  .map(([, i]) => JSON.parse(String((i as RequestInit).body)));

describe('the patient page', () => {
  it('sends rationale_viewed true with an override after the explanation was opened', async () => {
    signIn('physician');
    stubResizeObserver();
    const fetchMock = stubFetch({
      '/auth/me': meFor('physician'), '/patients/pt-1': DETAIL,
      '/patients/pt-1/shap-narrative/er_visit_30d': { narrative: 'Low risk because adherence is high.',
        prediction_type: 'er_visit_30d', narrative_source: 'template' },
      '/patients/pt-1/override': { status: 'override_recorded' },
    });
    await act(async () => {
      render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
    });
    await screen.findByRole('heading', { level: 1 });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    fireEvent.click(screen.getByRole('button', { name: 'Explain this score in plain words' }));
    await screen.findByText('Low risk because adherence is high.');

    const form = screen.getByRole('form', { name: /override the .* score/i });
    fireEvent.change(within(form).getByLabelText(/your risk estimate/i), { target: { value: '20' } });
    fireEvent.change(within(form).getByLabelText(/reason for the override/i), { target: { value: 'Two ER visits last month' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save override' }));
    await within(form).findByText(/Override saved/);

    const [body] = postBodies(fetchMock, '/patients/pt-1/override');
    expect(body.rationale_viewed).toBe(true);
    expect(body.decision_seconds).toBeGreaterThanOrEqual(0);
    expect(body.decision_seconds).toBeLessThanOrEqual(3600);
    expect(sessionStorage.getItem('pc.reliance.pt-1')).toBeNull();   // cleared after the decision
  });
});

describe('the approvals page', () => {
  const row = {
    recommendation_id: 'rec-2', patient_id: 'p-2', mrn: 'PC-0000002', patient_name: 'Ben Okafor',
    prediction_type: 'er_visit_30d', predicted_probability: 0.12, risk_band: 'low', threshold: 0.4,
    visit_type: 'urgent_clinic', window_start: '2026-11-28', window_end: '2026-11-30', status: 'pending',
    created_at: '2026-11-27', decided_by: null, reason_category: null, reason: null, flag: null,
  };
  const queue = { items: [row], count: 1, clinical: true, can_decide: true, can_schedule: false, flags_visible: true,
    flagged_count: 0, reason_categories: ['clinical_judgement'], visit_types: ['urgent_clinic'] };

  it('carries an explanation opened on the patient page into the approval', async () => {
    rationaleViewed('p-2');
    signIn('physician');
    const fetchMock = stubFetch({ '/approvals/queue': queue, '/approvals/rec-2/decision': { status: 'approved' } });
    render(<ApprovalsPage />);
    const tr = (await screen.findByText('Ben Okafor')).closest('tr')!;
    fireEvent.click(within(tr).getByRole('button', { name: 'Approve' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Approve visit for Ben Okafor' }));
    await waitFor(() => expect(postBodies(fetchMock, '/approvals/rec-2/decision')).toHaveLength(1));
    const [body] = postBodies(fetchMock, '/approvals/rec-2/decision');
    expect(body).toEqual({ action: 'approved', rationale_viewed: true, decision_seconds: expect.any(Number) });
  });

  it('starts no clock for a role that cannot decide', async () => {
    signIn('coordinator');
    stubFetch({ '/approvals/queue': { ...queue, can_decide: false, can_schedule: true } });
    render(<ApprovalsPage />);
    await screen.findByText('Ben Okafor');
    expect(sessionStorage.getItem('pc.reliance.p-2')).toBeNull();
  });
});
