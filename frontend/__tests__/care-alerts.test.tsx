import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import CareAlertsPage from '../app/care-alerts/page';
import { describe as say, type CareAlert } from '../lib/careAlerts';
import { expectNoAxeViolations } from './helpers/axe';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

beforeEach(() => resetMe());

// Care-team alerts (backend/app/routers/care_alerts.py): the page shows what the server sends for the role, and
// "Mark as seen" is the only action.

const HIGH: CareAlert = {
  id: 7, kind: 'risk_change', severity: 'high', route_role: 'physician', immediate: true, created_at: '2026-12-01T00:00:00Z',
  acknowledged: false, patient_id: 'p1', mrn: 'PC-0000001', name: 'Zelda Quill',
  details: { from_level: null, to_level: 'high', reasons: [{ target: 'er_visit_30d', probability: 0.3, rule: 'er_threshold' }] },
};
const OUTREACH: CareAlert = {
  id: 8, kind: 'missed_doses', severity: 'high', route_role: 'nurse', immediate: false, created_at: '2026-12-01T00:00:00Z',
  acknowledged: false, patient_id: 'p1', mrn: 'PC-0000001', name: 'Zelda Quill',
  details: { medication: 'furosemide', missed_in_a_row: 3, first_missed: '2026-05-03' },
};

describe('alert wording', () => {
  it('names the model score behind a risk alert and the medication of an outreach item', () => {
    expect(say(HIGH)).toBe("Risk level moved to high: ER visit, 30 days 30.0%, at or above the model's threshold");
    expect(say(OUTREACH)).toBe('3 missed doses in a row of furosemide since 2026-05-03: reach out to the patient');
    expect(say({ ...HIGH, severity: 'low', details: { from_level: 'high', to_level: 'low' } }))
      .toBe('Risk level moved from high to low');
  });
});

describe('care-team alerts page', () => {
  it('lists the physician alerts and marks one as seen', async () => {
    signIn('physician');
    const fetchMock = stubFetch({
      '/care-alerts': { alerts: [HIGH], role: 'physician', deidentified: false },
      '/care-alerts/7/acknowledge': { id: 7, acknowledged: true },
      '/auth/me': { ...meFor('physician', 'dr.kim'), demo: false },
    });
    const { container } = render(<CareAlertsPage />);
    const table = await screen.findByRole('table');
    expect(within(table).getByText('High: immediate')).toBeTruthy();
    expect(within(table).getByRole('link', { name: 'Zelda Quill' })).toBeTruthy();
    await expectNoAxeViolations(container);
    fireEvent.click(await screen.findByRole('button', { name: 'Mark as seen' }));
    await waitFor(() => expect(calls(fetchMock).some(c => c.path === '/care-alerts/7/acknowledge' && c.method === 'POST')).toBe(true));
  });

  it('gives a shared demo login no "Mark as seen" button', async () => {
    signIn('nurse');
    stubFetch({ '/care-alerts': { alerts: [{ ...HIGH, route_role: 'nurse', severity: 'moderate', immediate: false }],
      role: 'nurse', deidentified: false }, '/auth/me': meFor('nurse') });
    render(<CareAlertsPage />);
    const table = await screen.findByRole('table');
    await waitFor(() => expect(within(table).queryByRole('button')).toBeNull());
    expect(within(table).queryByText('Action')).toBeNull();
  });

  it('shows the admin MRNs and no action', async () => {
    signIn('admin');
    stubFetch({
      '/care-alerts': { alerts: [{ ...HIGH, patient_id: undefined, name: undefined }], role: 'admin', deidentified: true },
      '/auth/me': meFor('admin'),
    });
    render(<CareAlertsPage />);
    const table = await screen.findByRole('table');
    expect(within(table).getByText('PC-0000001')).toBeTruthy();
    expect(within(table).queryByRole('button')).toBeNull();
    expect(within(table).getByText('physician')).toBeTruthy();
  });

  it('a role the server refuses gets the denied state', async () => {
    signIn('pharmacist');
    const fetchMock = stubFetch({ '/auth/me': meFor('pharmacist') });
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => new URL(String(input)).pathname === '/care-alerts'
      ? new Response('{"detail":"Your role is not authorized for this action"}', { status: 403 })
      : new Response(JSON.stringify(meFor('pharmacist')), { status: 200 }));
    render(<CareAlertsPage />);
    expect(await screen.findByRole('heading', { level: 1 })).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
  });
});
