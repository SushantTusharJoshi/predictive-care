import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import PatientsPage from '../app/dashboard/patients/page';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch } from './helpers/portal';

// FR-3.3.1: the physician and admin list rows show each target's nightly stored score as a band with its model
// version and scored date (the server's stored_risk); a patient without a stored score reads "Not scored yet".

vi.mock('../components/Nav', () => ({ default: () => null }));
vi.mock('../components/RoleDenied', async (orig) => ({
  ...(await orig<typeof import('../components/RoleDenied')>()),
  RoleGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

beforeEach(() => { resetMe(); window.history.replaceState(null, '', '/'); });

const SCORED = {
  care_need_90d: { band: 'moderate', calibrated: true, model_version: '20261204T010000Z-abc', scored_at: '2026-12-04T07:31:00+00:00' },
  er_visit_30d: { band: null, calibrated: false, model_version: '20261204T010000Z-abc', scored_at: '2026-12-04T07:31:00+00:00' },
};
const row = (id: string, first: string, extra: object) => ({
  patient_id: id, first_name: first, last_name: 'Diaz', age: 60, gender: 'F', bmi: 27, adherence_archetype: 'good',
  risk_scores: null, risk_calibrated: null, ...extra,
});
const list = (patients: object[], status = 'ok') => ({ patients, total: patients.length, page: 1, total_pages: 1, stored_risk_status: status });

async function cellFor(name: string) {
  const link = await screen.findByRole('link', { name });
  return within(link.closest('tr')!);
}

describe('nightly risk bands on the patient list', () => {
  it('shows the physician each stored band with its model version and date, and "Not scored yet" without one', async () => {
    signIn('physician');
    stubFetch({
      '/patients': list([row('p1', 'Ana', { stored_risk: SCORED }), row('p2', 'Bea', { stored_risk: null })]),
      '/auth/me': meFor('physician'),
    });
    render(<PatientsPage />);
    expect(await screen.findByRole('columnheader', { name: 'Nightly risk band' })).toBeTruthy();
    const ana = await cellFor('Ana Diaz');
    expect(ana.getByText('Care need within 90 days')).toBeTruthy();
    expect(ana.getByText('Moderate risk').closest('[data-risk]')!.getAttribute('data-risk')).toBe('moderate');
    // an uncalibrated score gets no band, never a guessed one
    expect(ana.getByText('No band (uncalibrated score)')).toBeTruthy();
    expect(ana.getByText('Model 20261204T010000Z-abc, scored Dec 4, 2026 (UTC)')).toBeTruthy();
    const bea = await cellFor('Bea Diaz');
    expect(bea.getByText('Not scored yet')).toBeTruthy();
    expect(bea.queryByText(/risk$/)).toBeNull();
  });

  it('says the bands are unavailable when the server could not read them', async () => {
    signIn('physician');
    stubFetch({ '/patients': list([row('p1', 'Ana', { stored_risk: null })], 'unavailable'), '/auth/me': meFor('physician') });
    render(<PatientsPage />);
    const ana = await cellFor('Ana Diaz');
    expect(ana.getByText('Unavailable')).toBeTruthy();
    expect(ana.queryByText('Not scored yet')).toBeNull();
  });

  it('shows the admin the band on a de-identified row (MRN, no name link)', async () => {
    signIn('admin');
    const adminRow = { mrn: 'PC-0000001', age: 60, gender: 'F', bmi: 27, adherence_archetype: 'good',
      risk_scores: { care_need_90d: 0.1 }, risk_calibrated: { care_need_90d: true }, stored_risk: SCORED };
    stubFetch({ '/patients': list([adminRow]), '/auth/me': meFor('admin') });
    render(<PatientsPage />);
    const mrn = await screen.findByText('PC-0000001');
    const cells = within(mrn.closest('tr')!);
    expect(cells.getByText('Moderate risk')).toBeTruthy();
    expect(cells.getByText('Model 20261204T010000Z-abc, scored Dec 4, 2026 (UTC)')).toBeTruthy();
    expect(screen.queryByRole('link', { name: /Diaz/ })).toBeNull();
  });

  it('has no band column for a role whose rows carry no stored_risk (the nurse)', async () => {
    signIn('nurse');
    const nurseRow = row('p1', 'Ana', {});
    stubFetch({ '/patients': { patients: [nurseRow], total: 1, page: 1, total_pages: 1 }, '/auth/me': meFor('nurse') });
    render(<PatientsPage />);
    await screen.findByRole('link', { name: 'Ana Diaz' });
    expect(screen.queryByRole('columnheader', { name: 'Nightly risk band' })).toBeNull();
    expect(screen.queryByText('Not scored yet')).toBeNull();
  });
});
