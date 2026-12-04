import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubResizeObserver } from './helpers/portal';

// FR-3.4.2 and FR-3.4.3: rate or override a score on the clinician patient page, through the existing
// /feedback and /override APIs. Reason required for an override, server errors shown in the form, result shown after save.

vi.mock('../components/Nav', () => ({ default: () => null }));

const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: { er_visit_30d: { probability: 0.0078, risk_level: 'low', calibrated: true, threshold: 0.077,
    flagged: false, top_features: [] } },
};

type Reply = { status: number; body: unknown };
function stub(role: string, replies: Record<string, Reply | ((init?: RequestInit) => Reply)> = {}) {
  const routes: Record<string, Reply | ((init?: RequestInit) => Reply)> = {
    '/auth/me': { status: 200, body: meFor(role) }, '/patients/pt-1': { status: 200, body: DETAIL }, ...replies,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    const r = routes[path];
    if (!r) return new Response('not found', { status: 404 });
    const { status, body } = typeof r === 'function' ? r(init) : r;
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

async function open(role: string, replies?: Record<string, Reply | ((init?: RequestInit) => Reply)>) {
  signIn(role);
  stubResizeObserver();
  const fetchMock = stub(role, replies);
  let utils: ReturnType<typeof render>;
  await act(async () => {
    utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
  fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
  return { fetchMock, ...utils! };
}

const posts = (fetchMock: ReturnType<typeof vi.fn>, path: string) => fetchMock.mock.calls
  .filter(([u, i]) => new URL(String(u)).pathname === path && (i as RequestInit)?.method === 'POST')
  .map(([, i]) => JSON.parse(String((i as RequestInit).body)));

beforeEach(() => resetMe());
afterEach(() => resetMe());

describe('rate a score (FR-3.4.3)', () => {
  it('needs a rating, then posts it and shows what was saved', async () => {
    const { fetchMock, container } = await open('physician', {
      '/patients/pt-1/feedback': { status: 200, body: { status: 'recorded', rating: 'partially_correct' } },
    });
    const form = screen.getByRole('form', { name: /rate the .* score/i });
    fireEvent.click(within(form).getByRole('button', { name: 'Save rating' }));
    expect((await within(form).findAllByText('Choose how correct this score is')).length).toBeGreaterThan(0);
    expect(posts(fetchMock, '/patients/pt-1/feedback')).toEqual([]);

    fireEvent.change(within(form).getByLabelText('How correct is this score?'), { target: { value: 'partially_correct' } });
    fireEvent.change(within(form).getByLabelText(/why/i), { target: { value: 'ER visit came a week later' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save rating' }));
    expect(await within(form).findByText('Rating saved: Partially correct. Reason: ER visit came a week later.')).toBeTruthy();
    expect(posts(fetchMock, '/patients/pt-1/feedback')).toEqual([
      { prediction_type: 'er_visit_30d', rating: 'partially_correct', reason: 'ER visit came a week later' }]);
    await expectNoAxeViolations(container);
  });
});

describe('override a score (FR-3.4.2)', () => {
  it('requires a reason of 5 characters and a value from 0 to 100 before it posts', async () => {
    const { fetchMock } = await open('physician');
    const form = screen.getByRole('form', { name: /override the .* score/i });
    fireEvent.change(within(form).getByLabelText(/your risk estimate/i), { target: { value: '140' } });
    fireEvent.change(within(form).getByLabelText(/reason for the override/i), { target: { value: 'abcd' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save override' }));
    expect((await within(form).findAllByText('Enter the new risk as a percent from 0 to 100')).length).toBeGreaterThan(0);
    expect(within(form).getAllByText('Enter a reason of at least 5 characters').length).toBeGreaterThan(0);
    expect(posts(fetchMock, '/patients/pt-1/override')).toEqual([]);
  });

  it('posts the override as 0 to 1 and shows the saved result', async () => {
    const { fetchMock } = await open('physician', {
      '/patients/pt-1/override': { status: 200, body: { status: 'override_recorded' } },
    });
    const form = screen.getByRole('form', { name: /override the .* score/i });
    fireEvent.change(within(form).getByLabelText(/your risk estimate/i), { target: { value: '20' } });
    fireEvent.change(within(form).getByLabelText(/reason for the override/i), { target: { value: 'Two ER visits last month' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save override' }));
    expect(await within(form).findByText(/Override saved: 0\.8% changed to 20\.0%\. Reason: Two ER visits last month\./))
      .toBeTruthy();
    expect(posts(fetchMock, '/patients/pt-1/override')).toEqual([{ prediction_type: 'er_visit_30d',
      original_value: 0.0078, overridden_value: 0.2, reason: 'Two ER visits last month',
      // research seed (reliance): the risk card was open, the explanation was not (lib/reliance.ts)
      rationale_viewed: false, decision_seconds: expect.any(Number) }]);
  });

  it('shows the server validation error in the form', async () => {
    await open('physician', {
      '/patients/pt-1/override': { status: 422, body: { detail: [{ loc: ['body', 'reason'],
        msg: 'Value error, a reason of at least 5 characters is required to override a prediction' }] } },
    });
    const form = screen.getByRole('form', { name: /override the .* score/i });
    fireEvent.change(within(form).getByLabelText(/your risk estimate/i), { target: { value: '5' } });
    // a reason the client accepts and the server refuses, so the 422 detail is what shows
    fireEvent.change(within(form).getByLabelText(/reason for the override/i), { target: { value: 'seen.' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save override' }));
    expect(await within(form).findByText('a reason of at least 5 characters is required to override a prediction'))
      .toBeTruthy();
    expect(within(form).queryByText(/Override saved/)).toBeNull();
  });

  it('shows a refusal from the server as a role message', async () => {
    await open('physician', { '/patients/pt-1/feedback': { status: 403, body: { detail: 'Forbidden' } } });
    const form = screen.getByRole('form', { name: /rate the .* score/i });
    fireEvent.change(within(form).getByLabelText('How correct is this score?'), { target: { value: 'incorrect' } });
    fireEvent.click(within(form).getByRole('button', { name: 'Save rating' }));
    expect(await within(form).findByText('Your role cannot rate this score for this patient.')).toBeTruthy();
  });
});

describe('role rules', () => {
  it('gives the forms only to a role with override_predictions (physician, not admin)', async () => {
    await open('admin');
    expect(screen.queryByRole('form', { name: /override the .* score/i })).toBeNull();
    expect(screen.queryByRole('form', { name: /rate the .* score/i })).toBeNull();
  });
});
