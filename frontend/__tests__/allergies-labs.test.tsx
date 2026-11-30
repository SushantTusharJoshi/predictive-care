import { Suspense } from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import PatientHome from '../components/portal/PatientHome';
import { allergySummary } from '../components/clinical/Allergies';
import { labRangeStatus } from '../components/clinical/PatientSections';
import { validateProfile, EMPTY_PROFILE } from '../app/signup/complete/validation';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// Recorded allergies (identity strip, record card, patient portal, sign-up field) and lab reference ranges.

const PENICILLIN = { allergy_id: 4, substance: 'Penicillin', reaction: 'Hives', severity: 'moderate',
  no_known_allergies: false, source: 'patient', recorded_by_role: 'patient', recorded_at: '2026-11-20T10:00:00' };
const DETAIL = {
  patient_id: 'pt-1', mrn: 'PC-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F',
  visibility: 'clinical_full', sdoh_risk_factors: [], diagnoses: [], medications: [], adherence_summary: [],
  recent_adherence: [], encounters: [], vitals: [], allergies: [PENICILLIN],
  predictions: { status: 'insufficient_data', reason: 'Fewer than 30 days of dose events.' },
  labs: [
    { lab_id: 'l1', test_name: 'hba1c', value: 7.2, unit: '%', reference_low: 4, reference_high: 5.6, lab_date: '2026-11-01' },
    { lab_id: 'l2', test_name: 'potassium', value: 3.1, unit: 'mmol/L', reference_low: 3.5, reference_high: 5.1, lab_date: '2026-11-01' },
    { lab_id: 'l3', test_name: 'sodium', value: 140, unit: 'mmol/L', reference_low: 135, reference_high: 145, lab_date: '2026-11-01' },
    { lab_id: 'l4', test_name: 'troponin', value: 0.01, unit: 'ng/mL', reference_low: null, reference_high: null, lab_date: '2026-11-01' },
  ],
};

beforeEach(() => { resetMe(); stubResizeObserver(); });

async function openRecord(role: string, detail: unknown, extra = {}) {
  signIn(role);
  const fetchMock = stubFetch({ '/auth/me': meFor(role), '/patients/pt-1': detail, ...extra });
  await act(async () => {
    render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  return fetchMock;
}

describe('allergies', () => {
  it('reads "Not recorded" unless something, or an explicit NKDA, is recorded', () => {
    expect(allergySummary(undefined)).toBe('Not recorded');
    expect(allergySummary([])).toBe('Not recorded');
    expect(allergySummary([{ allergy_id: 1, substance: null, no_known_allergies: true }])).toBe('No known drug allergies');
    expect(allergySummary([PENICILLIN, { ...PENICILLIN, allergy_id: 5, substance: 'Latex' }])).toBe('Penicillin, Latex');
  });

  it('shows the recorded allergies in the strip and lets a nurse record or mark one entered in error', async () => {
    const fetchMock = await openRecord('nurse', DETAIL, {
      '/patients/pt-1/allergies': { allergy_id: 9, status: 'recorded' },
      '/patients/pt-1/allergies/4/entered-in-error': { allergy_id: 4, status: 'entered_in_error' },
    });
    expect(screen.getByRole('region', { name: 'Patient' }).textContent).toContain('AllergiesPenicillin');
    const list = screen.getByRole('list', { name: 'Recorded allergies' });
    expect(within(list).getByText('Hives. Moderate reaction. Reported by the patient')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Record an allergy' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save allergy' }));
    expect((await within(dialog).findByRole('alert')).textContent).toMatch(/Enter the substance/);
    fireEvent.change(within(dialog).getByLabelText(/^Substance/), { target: { value: ' Latex ' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save allergy' }));
    await screen.findByText('Allergy saved.');

    fireEvent.click(screen.getByRole('button', { name: 'Mark Penicillin entered in error' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Mark entered in error' }));
    await screen.findByText(/Marked entered in error/);
    const writes = calls(fetchMock).filter(c => c.method === 'POST');
    expect(writes).toEqual([
      { path: '/patients/pt-1/allergies', method: 'POST', body: { substance: 'Latex' } },
      { path: '/patients/pt-1/allergies/4/entered-in-error', method: 'POST', body: undefined },
    ]);
  });

  it('gives the de-identified admin no allergies and no allergy controls', async () => {
    const { allergies: _a, first_name: _f, last_name: _l, ...rest } = DETAIL;
    await openRecord('admin', { ...rest, visibility: 'deidentified', mrn: 'PC-1' });
    expect(screen.queryByText(/Allerg/)).toBeNull();
    expect(screen.queryByRole('button', { name: /allergy/i })).toBeNull();
  });

  it('lets a patient add their own allergy from the portal, with no entered-in-error control', async () => {
    signIn('patient');
    const fetchMock = stubFetch({
      '/patients/me': { patient_id: 'own-1', mrn: 'PC-2', medications: [], adherence_summary: [], upcoming_visits: [],
        allergies: [], visibility: 'self' },
      '/patients/me/prescriptions': { uploads: [] },
      '/patients/own-1/allergies': { allergy_id: 1, status: 'recorded' },
    });
    const { container } = render(<PatientHome />);
    expect(await screen.findByText('Not recorded')).toBeTruthy();
    expect(screen.queryByText(/No known/)).toBeNull();
    expect(screen.queryByRole('button', { name: /entered in error/i })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Add an allergy' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByLabelText('No known drug allergies')).toBeNull();
    fireEvent.change(within(dialog).getByLabelText(/^Substance/), { target: { value: 'Peanuts' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save allergy' }));
    await screen.findByText('Allergy saved.');
    expect(calls(fetchMock).find(c => c.method === 'POST')).toEqual(
      { path: '/patients/own-1/allergies', method: 'POST', body: { substance: 'Peanuts' } });
    await expectNoAxeViolations(container);
  });

  it('validates the optional sign-up allergies field', () => {
    expect(validateProfile(EMPTY_PROFILE).allergies).toBeUndefined();
    expect(validateProfile({ ...EMPTY_PROFILE, allergies: 'penicillin, latex' }).allergies).toBeUndefined();
    expect(validateProfile({ ...EMPTY_PROFILE, allergies: 'peanut; <b>' }).allergies).toMatch(/letters, numbers/);
  });
});

describe('lab reference ranges', () => {
  it('works out low, normal and high only where a range is stored', () => {
    expect(DETAIL.labs.map(labRangeStatus)).toEqual(['high', 'low', 'normal', null]);
  });

  it('shows the status in words beside each value, and "Not supplied" only for a row without a range', async () => {
    await openRecord('physician', DETAIL);
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Labs and vitals' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Labs and vitals' }));
    const table = screen.getByRole('table', { name: /Lab results/ });
    // the Result cell (second column) of each row, and the Reference range cell (third)
    const cells = within(table).getAllByRole('row').slice(1).map(r => within(r).getAllByRole('cell').map(c => c.textContent));
    expect(cells.map(c => c[0])).toEqual(['7.2 %High', '3.1 mmol/LLow', '140.0 mmol/LNormal', '0.0 ng/mL']);
    expect(cells.map(c => c[1]).filter(r => r === 'Not supplied')).toHaveLength(1);
    expect(table.querySelectorAll('[data-range] svg')).toHaveLength(3);   // an icon with each word
  });
});
