import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import CareTeamHome from '../components/portal/CareTeamHome';
import { isLiveTarget, LIVE_TARGETS } from '../lib/risk';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// FR-3.1.1: a model trained with TRAIN_HORIZON_TARGETS also scores 7 and 14-day targets. The risk card shows them for
// review; follow-ups, ratings and overrides stay on the live 30 and 90-day targets, as the API requires.

vi.mock('../components/Nav', () => ({ default: () => null }));

const score = (probability: number) => ({ probability, risk_level: 'low', calibrated: true, threshold: 0.2,
  flagged: false, top_features: [] });
const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: { er_visit_30d: score(0.12), care_need_7d: score(0.05) },
};

async function open() {
  signIn('physician');
  stubResizeObserver();
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input)).pathname;
    const body = path === '/auth/me' ? meFor('physician') : path === '/patients/pt-1' ? DETAIL : null;
    return body ? new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
      : new Response('not found', { status: 404 });
  }));
  let utils: ReturnType<typeof render>;
  await act(async () => {
    utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
  fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
  return utils!;
}

beforeEach(() => resetMe());
afterEach(() => resetMe());

describe('7 and 14-day scores on the risk card', () => {
  it('lists the live targets the API accepts for follow-ups, ratings and overrides', () => {
    expect(LIVE_TARGETS).toEqual(['er_visit_30d', 'care_need_30d', 'care_need_90d']);
    expect(isLiveTarget('care_need_7d')).toBe(false);
    expect(isLiveTarget('er_visit_14d')).toBe(false);
  });

  it('shows a horizon score for review only, without follow-up, rating or override', async () => {
    const { container } = await open();
    const horizon = screen.getByRole('region', { name: 'Care need within 7 days' });
    const live = screen.getByRole('region', { name: 'ER visit within 30 days' });
    expect(within(horizon).getByText(/A shorter-horizon score, for review only/)).toBeTruthy();
    expect(within(live).queryByText(/A shorter-horizon score/)).toBeNull();
    expect(screen.getAllByText(/A shorter-horizon score, for review only/)).toHaveLength(1);
    expect(screen.queryByRole('form', { name: 'Rate the Care need within 7 days score' })).toBeNull();
    expect(screen.queryByRole('form', { name: 'Override the Care need within 7 days score' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Suggest follow-up for Care need within 7 days' })).toBeNull();
    // the live target keeps every action
    expect(screen.getByRole('form', { name: 'Rate the ER visit within 30 days score' })).toBeTruthy();
    expect(screen.getByRole('form', { name: 'Override the ER visit within 30 days score' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Suggest follow-up for ER visit within 30 days' })).toBeTruthy();
    await expectNoAxeViolations(container);
  });
});

describe('care team top risk', () => {
  it('picks the top risk among the live targets, never a horizon score', async () => {
    const row = { patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F' };
    stubFetch({
      '/patients': { patients: [row], total: 1, page: 1, page_size: 100, total_pages: 1 },
      '/patients/pt-1': { predictions: {
        er_visit_30d: { probability: 0.46, risk_level: 'moderate', calibrated: true },
        er_visit_14d: { probability: 0.81, risk_level: 'high', calibrated: true } } },
    });
    render(<CareTeamHome me={meFor('physician')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show top risk for Ava Bennett' }));
    expect(await screen.findByText(/ER visit within 30 days/)).toBeTruthy();
    expect(screen.queryByText(/ER visit within 14 days/)).toBeNull();
  });
});
