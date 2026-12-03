import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { AdherenceSection, LabsSection, OverviewSection } from '../components/clinical/PatientSections';
import PharmacyHome from '../components/portal/PharmacyHome';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// Rows the simulated clinic wrote come with `simulated: true` from the server (app/data/database_pg.py with
// app.sim.provenance); the patient record and the pharmacy view label exactly those rows "Simulated".

const PID = '00000000-0000-0000-0000-0000000000c1';

function iso(offsetDays: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const patient = {
  patient_id: PID, mrn: 'PC-0000009', first_name: 'Ana', last_name: 'Lee', age: 61,
  diagnoses: [], medications: [],
  encounters: [
    { encounter_id: 'e-sim', encounter_date: '2026-11-30', encounter_type: 'er', chief_complaint: 'chest pain', simulated: true },
    { encounter_id: 'e-real', encounter_date: '2026-08-02', encounter_type: 'office', chief_complaint: 'follow up', simulated: false },
    { encounter_id: 'e-old', encounter_date: '2026-07-01', encounter_type: 'office', chief_complaint: 'check' },
  ],
  labs: [],
  vitals: [
    { vital_id: 'v-real', vital_date: '2026-08-01', systolic_bp: 120, simulated: false },
    { vital_id: 'v-sim', vital_date: '2026-11-15', systolic_bp: 130, simulated: true },
  ],
  adherence_summary: [],
  recent_adherence: [
    { event_date: '2026-11-28', medication_name: 'metformin', taken: true, simulated: true },
    { event_date: '2026-11-29', medication_name: 'metformin', taken: false, simulated: true },
    { event_date: '2026-11-30', medication_name: 'metformin', taken: true, simulated: false },
  ],
};

function rowOf(table: HTMLElement, header: string) {
  return within(table).getByRole('rowheader', { name: new RegExp(header) }).closest('tr') as HTMLElement;
}

describe('patient record', () => {
  beforeEach(() => stubResizeObserver());

  it('labels the simulated encounters and vitals, and only those', async () => {
    const view = render(<><OverviewSection patient={patient} /><LabsSection patient={patient} /></>);
    const enc = screen.getByRole('table', { name: /Recent encounters/ });
    expect(within(rowOf(enc, 'Nov 30, 2026')).getByText('Simulated')).toBeTruthy();
    expect(within(rowOf(enc, 'Aug 2, 2026')).queryByText('Simulated')).toBeNull();
    expect(within(rowOf(enc, 'Jul 1, 2026')).queryByText('Simulated')).toBeNull(); // no flag: no label
    const vit = screen.getByRole('table', { name: /Recent vitals/ });
    expect(within(rowOf(vit, 'Nov 15, 2026')).getByText('Simulated')).toBeTruthy();
    expect(within(rowOf(vit, 'Aug 1, 2026')).queryByText('Simulated')).toBeNull();
    expect(view.container.querySelectorAll('[data-simulated]').length).toBe(2);
    await expectNoAxeViolations(view.container);
  });

  it('says how many dose reports in the chart window are simulated', () => {
    render(<AdherenceSection patient={patient} />);
    expect(screen.getByTestId('simulated-doses').textContent).toContain('2 of 3 dose reports in this window are simulated');
  });

  it('says nothing about simulation when no row is simulated', () => {
    const real = { ...patient, recent_adherence: patient.recent_adherence.map(e => ({ ...e, simulated: false })) };
    render(<AdherenceSection patient={real} />);
    expect(screen.queryByTestId('simulated-doses')).toBeNull();
  });
});

describe('pharmacy view', () => {
  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('labels a simulated last refill', async () => {
    const detail = {
      patient_id: PID, mrn: 'PC-0000009', first_name: 'Ana', last_name: 'Lee', age: 61,
      medications: [{ medication_id: 'm1', medication_name: 'metformin', active: true },
        { medication_id: 'm2', medication_name: 'atorvastatin', active: true }],
      adherence_summary: [],
      refills: [
        { medication_name: 'metformin', refill_date: iso(-10), supply_days: 30, expected_gap_days: 30, actual_gap_days: 30, simulated: true },
        { medication_name: 'atorvastatin', refill_date: iso(-20), supply_days: 90, expected_gap_days: 90, actual_gap_days: 90, simulated: false },
      ],
    };
    stubFetch({ '/pharmacy/inventory': { medications: [] }, '/patients': { patients: [detail] }, [`/patients/${PID}`]: detail });
    render(<PharmacyHome me={meFor('pharmacist')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    const meds = await screen.findByRole('table', { name: 'Medications, overdue refills first' });
    expect(within(rowOf(meds, 'Metformin')).getByText('Simulated')).toBeTruthy();
    expect(within(rowOf(meds, 'Atorvastatin')).queryByText('Simulated')).toBeNull();
  });
});
