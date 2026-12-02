import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import CareAlertsPage from '../app/care-alerts/page';
import { expectNoAxeViolations } from './helpers/axe';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

beforeEach(() => resetMe());

// FR-3.2.4: low-trust "Yes" answers wait on the care-team alerts page until a physician or nurse confirms or
// rejects them (backend/app/routers/dose_verifications.py).

const ITEM = {
  verification_id: 41, patient_id: 'p1', mrn: 'PC-0000001', patient_name: 'Zelda Quill', medication_name: 'metformin',
  event_date: '2026-12-02', status: 'pending', evidence: 'trust score 0.50, below the 0.60 threshold',
};

describe('dose answers to review', () => {
  it('shows the nurse the unverified answer with its evidence and confirms it', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({
      '/care-alerts': { alerts: [], role: 'nurse', deidentified: false },
      '/care-alerts/unverified-doses': { items: [ITEM], count: 1 },
      '/patients/p1/unverified-doses/41/decision': { verification_id: 41, status: 'confirmed', taken: true },
      '/auth/me': { ...meFor('nurse', 'rn.lee'), demo: false },
    });
    const { container } = render(<CareAlertsPage />);
    expect(await screen.findByText(/trust score 0.50, below the 0.60 threshold/)).toBeTruthy();
    expect(screen.getByText('Unverified, low confidence')).toBeTruthy();
    await expectNoAxeViolations(container);
    fireEvent.click(screen.getByRole('button', { name: 'Confirm taken: metformin, Zelda Quill' }));
    await waitFor(() => expect(calls(fetchMock).some(c => c.path === '/patients/p1/unverified-doses/41/decision'
      && c.method === 'POST' && c.body.decision === 'confirm')).toBe(true));
    expect(await screen.findByText('Confirmed: the dose now counts as taken.')).toBeTruthy();
  });

  it('is not shown to a role without verify_doses', async () => {
    signIn('coordinator');
    const fetchMock = stubFetch({
      '/care-alerts': { alerts: [], role: 'coordinator', deidentified: false },
      '/care-alerts/unverified-doses': { items: [ITEM], count: 1 },
      '/auth/me': meFor('coordinator'),
    });
    render(<CareAlertsPage />);
    await screen.findByText('No alerts for you right now');
    await waitFor(() => expect(calls(fetchMock).some(c => c.path === '/auth/me')).toBe(true));
    expect(calls(fetchMock).some(c => c.path === '/care-alerts/unverified-doses')).toBe(false);
    expect(screen.queryByText('Dose answers to review')).toBeNull();
  });
});
