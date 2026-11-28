import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import AdminHome, { deidentify } from '../components/portal/AdminHome';
import AdminPortalPage from '../app/portal/admin/page';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch } from './helpers/portal';

// PC-R1 admin home is de-identified: the MRN is the only patient identifier it may render. The server already
// strips names for the admin; these rows carry them anyway to prove the screen would not show them.

const NAMES = ['Zelda', 'Quigley', 'Zelda Quigley', 'Marco', 'Polo', 'zelda@example.test'];
const LEAKY_ROWS = [
  { mrn: 'PC-0000001', first_name: 'Zelda', last_name: 'Quigley', name: 'Zelda Quigley', patient_name: 'Zelda Quigley',
    email: 'zelda@example.test', patient_id: '00000000-0000-0000-0000-0000000000a1',
    risk_scores: { readmission_30d: 0.91, er_visit_90d: 0.35 }, risk_calibrated: { readmission_30d: true } },
  { mrn: 'PC-0000002', first_name: 'Marco', last_name: 'Polo', patient_name: 'Marco Polo',
    risk_scores: { readmission_30d: 0.12, er_visit_90d: 0.55 }, risk_calibrated: null },
];
const STATS = { total_patients: 600, avg_age: 52.3, er_visits_30d: 14, pending_recommendations: 9,
  by_archetype: { consistent: 300, erratic: 120 } };

function routes() {
  return { '/auth/me': meFor('admin'), '/stats': STATS, '/patients': { patients: LEAKY_ROWS, total: 2 } };
}

beforeEach(() => resetMe());

describe('admin home', () => {
  it('renders MRNs and risk, never a name, even when a response carries one', async () => {
    signIn('admin');
    stubFetch(routes());
    const { container } = render(<AdminHome me={meFor('admin')} />);

    const table = await screen.findByTestId('admin-risk-table');
    expect(within(table).getByText('PC-0000001')).toBeTruthy();
    expect(within(table).getByText('91.0%')).toBeTruthy();
    expect(await screen.findByText('600')).toBeTruthy();
    for (const n of NAMES) expect(container.textContent).not.toContain(n);
    expect(container.textContent).not.toContain('00000000-0000-0000-0000-0000000000a1');
  });

  it('the whole admin page, nav included, renders no patient name', async () => {
    signIn('admin');
    stubFetch(routes());
    const { container } = render(<AdminPortalPage />);
    await screen.findByTestId('admin-risk-table');
    for (const n of NAMES) expect(container.textContent).not.toContain(n);
    expect(screen.getAllByRole('link', { name: 'Oversight' }).map(l => l.getAttribute('href'))).toContain('/oversight');
    expect(screen.getAllByRole('link', { name: 'Audit log' })[0].getAttribute('href')).toBe('/admin?tab=audit');
  });

  it('keeps only the MRN and risk fields of each row', () => {
    for (const row of deidentify(LEAKY_ROWS)) {
      expect(Object.keys(row).sort()).toEqual(['mrn', 'risk_calibrated', 'risk_scores']);
    }
  });

  it('shows a message when the server refuses', async () => {
    signIn('admin');
    stubFetch({});
    (globalThis.fetch as any).mockImplementation(async () => new Response('forbidden', { status: 403 }));
    render(<AdminHome me={meFor('admin')} />);
    expect(await screen.findByText('This information is not available for your role.')).toBeTruthy();
  });
});
