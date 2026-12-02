import { beforeEach, describe, expect, it } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { Suspense } from 'react';
import PatientDetailPage from '../app/patient/[id]/page';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// FR-3.2.5: the clinician patient view shows the adherence pattern next to each medication's trust score.

const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: { status: 'insufficient_data', reason: 'x' },
};
const TRUST = { patient_id: 'pt-1', trust_scores: [
  { medication_name: 'lisinopril', score: 0.71, archetype: { key: 'unreliable_reporter', label: 'Unreliable Reporter',
    rule: 'reported taken 92% of doses in 90 days, refills 1.40 times the expected gap',
    action: 'Needs a clinician conversation: reports and refills disagree.' } },
  { medication_name: 'metformin', score: 0.91, archetype: { key: 'consistent_adherer', label: 'Consistent Adherer',
    rule: 'trust score 0.91 above 0.85', action: 'No intervention needed.' } },
] };

beforeEach(() => resetMe());

async function open(role: string) {
  signIn(role);
  stubResizeObserver();
  stubFetch({ '/auth/me': meFor(role), '/patients/pt-1': DETAIL, '/patients/pt-1/trust-scores': TRUST });
  await act(async () => {
    render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
}

describe('trust and adherence pattern tab', () => {
  it('shows the pattern next to the trust score for a physician', async () => {
    await open('physician');
    fireEvent.click(await screen.findByRole('tab', { name: 'Trust and adherence pattern' }));
    const table = await screen.findByRole('table', { name: 'Trust score and adherence pattern per medication' });
    const row = within(table).getByRole('rowheader', { name: 'Lisinopril' }).closest('tr') as HTMLElement;
    expect(within(row).getByText('0.71')).toBeTruthy();
    expect(within(row).getByText('Unreliable Reporter')).toBeTruthy();
    expect(within(row).getByText(/refills 1.40 times/)).toBeTruthy();
    expect(within(table).getByText('Consistent Adherer')).toBeTruthy();
  });

  it('is not offered to a nurse, whose view has no trust scores', async () => {
    await open('nurse');
    expect(screen.queryByRole('tab', { name: 'Trust and adherence pattern' })).toBeNull();
  });
});
