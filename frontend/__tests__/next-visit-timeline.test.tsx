import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, render, screen, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import { timeline } from '../components/clinical/NextVisitTimeline';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubResizeObserver } from './helpers/portal';

// FR-3.3.1: the clinician patient page lists scheduled, recommended (approved, not booked) and pending visits in date
// order, from the upcoming_visits the server already sends to roles that see visits.

vi.mock('../components/Nav', () => ({ default: () => null }));

const VISITS = [
  { recommendation_id: 'r-pending', visit_type: 'primary_care', window_start: '2099-12-20', window_end: '2099-12-27',
    status: 'pending', visit_date: null },
  { recommendation_id: 'r-booked', visit_type: 'urgent_clinic', window_start: '2099-12-05', window_end: '2099-12-07',
    status: 'approved', visit_date: '2099-12-06' },
  { recommendation_id: null, visit_type: 'cardiology', window_start: null, window_end: null, status: 'self_reported',
    visit_date: '2100-01-15' },
  { recommendation_id: 'r-approved', visit_type: 'telehealth_checkin', window_start: '2099-12-10',
    window_end: '2099-12-30', status: 'modified', visit_date: null },
];

const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  upcoming_visits: VISITS,
};

async function open(role: string, detail: object = DETAIL) {
  signIn(role);
  stubResizeObserver();
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = new URL(String(input)).pathname;
    const body = path === '/auth/me' ? meFor(role) : path === '/patients/pt-1' ? detail : null;
    return body ? new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })
      : new Response('not found', { status: 404 });
  }));
  let utils: ReturnType<typeof render>;
  await act(async () => {
    utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  return utils!;
}

beforeEach(() => resetMe());
afterEach(() => resetMe());

describe('timeline order and kinds', () => {
  it('sorts by the booked date, else the window start, and names each kind', () => {
    const out = timeline(VISITS);
    expect(out.map(v => [v.at, v.kind.label])).toEqual([
      ['2099-12-06', 'Scheduled'],
      ['2099-12-10', 'Recommended, not booked yet'],
      ['2099-12-20', 'Pending clinician approval'],
      ['2100-01-15', 'Scheduled'],
    ]);
  });

  it('leaves out a booked visit before today but keeps a passed window that is not booked', () => {
    const out = timeline([
      { recommendation_id: 'past', status: 'approved', window_start: '2026-11-01', visit_date: '2026-11-03' },
      { recommendation_id: 'today', status: 'approved', window_start: '2026-12-01', visit_date: '2026-12-05' },
      { recommendation_id: 'overdue', status: 'approved', window_start: '2026-11-10', visit_date: null },
    ], '2026-12-05');
    expect(out.map(v => v.recommendation_id)).toEqual(['overdue', 'today']);
  });

  it('leaves out a visit in no known state', () => {
    expect(timeline([{ status: 'rejected', window_start: '2026-12-01' }])).toEqual([]);
  });
});

describe('next visits on the clinician patient page (FR-3.3.1)', () => {
  it('shows the four visits in date order for a physician', async () => {
    const { container } = await open('physician');
    const list = await screen.findByRole('list', { name: 'Next visits, earliest first' });
    const rows = within(list).getAllByRole('listitem').map(li => li.textContent);
    expect(rows).toEqual([
      expect.stringMatching(/^Dec 6, 2099.*Urgent clinic.*Scheduled/),
      expect.stringMatching(/^Dec 10, 2099.*Telehealth checkin.*Recommended, not booked yet.*Window Dec 10, 2099 to Dec 30, 2099/),
      expect.stringMatching(/^Dec 20, 2099.*Primary care.*Pending clinician approval/),
      expect.stringMatching(/^Jan 15, 2100.*Cardiology.*Scheduled/),
    ]);
    await expectNoAxeViolations(container);
  });

  it('shows it to a nurse too', async () => {
    await open('nurse');
    expect(await screen.findByRole('list', { name: 'Next visits, earliest first' })).toBeTruthy();
  });

  it('shows an empty state when nothing is coming up', async () => {
    await open('physician', { ...DETAIL, upcoming_visits: [] });
    expect(await screen.findByText('No upcoming visits')).toBeTruthy();
  });

  it('is not shown to a role without clinical access', async () => {
    await open('coordinator');
    expect(screen.queryByRole('heading', { name: 'Next visits' })).toBeNull();
  });
});
