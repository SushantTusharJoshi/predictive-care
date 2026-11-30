import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PharmacyHome from '../components/portal/PharmacyHome';
import CoordinatorHome from '../components/portal/CoordinatorHome';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// The pharmacist and coordinator homes read as work queues (what needs action first) and render only the
// fields their view allows. Each payload below also carries fields the role must never see, as if the server
// had leaked them, to prove the page itself never shows them (rules 35 and 40).

const PID = '00000000-0000-0000-0000-0000000000b1';

function iso(offsetDays: number): string {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const LEAKED = {
  diagnoses: [{ code: 'E11.9', description: 'LEAK-DIAGNOSIS' }],
  labs: [{ name: 'LEAK-LAB', value: 9.1 }],
  vitals: [{ name: 'LEAK-VITAL', value: 140 }],
  notes: 'LEAK-NOTE',
  email: 'leak@example.test',
  phone: '555-0100-LEAK',
  address_city: 'LEAK-CITY',
  risk_scores: { overall: 0.91, label: 'LEAK-RISK' },
  shap_values: [{ feature: 'LEAK-SHAP', value: 0.4 }],
  prediction: 'LEAK-PREDICTION',
  medications: [{ medication_name: 'LEAK-MEDICATION' }],
};

describe('pharmacy home', () => {
  const inventory = {
    medications: [
      { medication_name: 'lisinopril', active_patients: 1876, refills_90d: 5203, late_refills_90d: 441, avg_supply_days: 30 },
      { medication_name: 'metformin', active_patients: 2140, refills_90d: 5980, late_refills_90d: 612, avg_supply_days: 30 },
      { medication_name: 'insulin_glargine', active_patients: 498, refills_90d: 1402, late_refills_90d: 233, avg_supply_days: null },
    ],
  };
  const list = { patients: [{ patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61, ...LEAKED }] };
  const detail = {
    ...LEAKED,
    patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61,
    medications: [
      { medication_id: 'm1', medication_name: 'atorvastatin', active: true },
      { medication_id: 'm2', medication_name: 'metformin', active: true },
      { medication_id: 'm3', medication_name: 'aspirin', active: false },
    ],
    adherence_summary: [{ medication_name: 'metformin', adherence_pct: 74 }],
    refills: [
      { medication_name: 'atorvastatin', refill_date: iso(-20), supply_days: 90, expected_gap_days: 90, actual_gap_days: 90 },
      { medication_name: 'metformin', refill_date: iso(-35), supply_days: 30, expected_gap_days: 30, actual_gap_days: 34 },
    ],
  };

  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('puts late refills first, sorts inventory by late refills, and right-aligns the numbers', async () => {
    stubFetch({ '/pharmacy/inventory': inventory, '/patients': list });
    const view = render(<PharmacyHome me={meFor('pharmacist')} />);

    const table = await screen.findByRole('table', { name: /Refills by medication/ });
    const firstCells = within(table).getAllByRole('rowheader').map(c => c.textContent);
    expect(firstCells).toEqual(['Metformin', 'Lisinopril', 'Insulin glargine']);
    const late = within(table).getAllByRole('cell')[0];
    expect(late.className).toContain('is-numeric');
    expect(screen.getByText('1,286')).toBeTruthy(); // 612 + 441 + 233 late refills, last 90 days
    await screen.findByRole('table', { name: 'Patients, by last name' });
    await expectNoAxeViolations(view.container);
  });

  it('shows one patient\'s medications, overdue first, and never a forbidden field', async () => {
    const fetchMock = stubFetch({ '/pharmacy/inventory': inventory, '/patients': list, [`/patients/${PID}`]: detail,
      [`/patients/${PID}/refill-flags`]: { status: 'flagged' } });
    const view = render(<PharmacyHome me={meFor('pharmacist')} />);

    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    const meds = await screen.findByRole('table', { name: 'Medications, overdue refills first' });
    const rows = within(meds).getAllByRole('rowheader').map(c => c.textContent);
    expect(rows).toEqual(['Metformin', 'Atorvastatin', 'Aspirin']);
    expect(within(meds).getByText('Overdue')).toBeTruthy();
    expect(within(meds).getByText('On track')).toBeTruthy();
    expect(within(meds).getByText('4 days late')).toBeTruthy();

    expect(view.container.textContent).not.toMatch(/LEAK/);
    expect(view.container.innerHTML).not.toContain('leak@example.test');
    await expectNoAxeViolations(view.container);

    fireEvent.click(screen.getByRole('button', { name: 'Flag refill issue for Metformin' }));
    expect(await screen.findByText('Flagged: late refill')).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([
      { path: `/patients/${PID}/refill-flags`, method: 'POST', body: { medication_name: 'metformin', issue: 'late_refill' } },
    ]);
  });

  it('records a dispensed refill from a medication row, then reloads the patient', async () => {
    const fetchMock = stubFetch({ '/pharmacy/inventory': inventory, '/patients': list, [`/patients/${PID}`]: detail,
      [`/patients/${PID}/refills`]: { refill_id: 'r-9', status: 'recorded' } });
    const view = render(<PharmacyHome me={meFor('pharmacist')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Record a refill of Metformin' }));
    const dialog = await screen.findByRole('dialog', { name: 'Record a refill of metformin' });
    await expectNoAxeViolations(dialog);

    // a bad supply shows the summary and an inline error, and keeps what was typed
    fireEvent.change(within(dialog).getByLabelText(/Days of supply/), { target: { value: '0' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save refill' }));
    expect(await within(dialog).findByRole('alert')).toBeTruthy();
    expect(within(dialog).getAllByText('Enter the days of supply as a whole number from 1 to 365').length).toBe(2);

    fireEvent.change(within(dialog).getByLabelText(/Days of supply/), { target: { value: '90' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save refill' }));
    expect(await screen.findByText('Refill of Metformin recorded.')).toBeTruthy();
    const posts = calls(fetchMock).filter(c => c.method === 'POST');
    expect(posts).toEqual([{ path: `/patients/${PID}/refills`, method: 'POST',
      body: { medication_name: 'metformin', refill_date: iso(0), supply_days: 90 } }]);
    await waitFor(() => expect(calls(fetchMock).filter(c => c.path === `/patients/${PID}`).length).toBe(2));
  });

  it('leaves the refill control out without record_refills', async () => {
    stubFetch({ '/pharmacy/inventory': inventory, '/patients': list, [`/patients/${PID}`]: detail });
    const me = { ...meFor('pharmacist'), permissions: meFor('pharmacist').permissions.filter(p => p !== 'record_refills') };
    render(<PharmacyHome me={me} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    await screen.findByRole('table', { name: 'Medications, overdue refills first' });
    expect(screen.queryByRole('button', { name: /Record a refill/ })).toBeNull();
  });

  it('leaves the flag control out for an account without flag_refills', async () => {
    stubFetch({ '/pharmacy/inventory': inventory, '/patients': list, [`/patients/${PID}`]: detail });
    const me = { ...meFor('pharmacist'), permissions: meFor('pharmacist').permissions.filter(p => p !== 'flag_refills') };
    render(<PharmacyHome me={me} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    await screen.findByRole('table', { name: 'Medications, overdue refills first' });
    expect(screen.queryByRole('button', { name: /Flag refill issue/ })).toBeNull();
    expect(screen.queryByText('Report a refill problem')).toBeNull();
  });

  it('offers a retry when inventory fails', async () => {
    let fail = true;
    stubFetch({ '/patients': list, '/pharmacy/inventory': () => { if (fail) throw new Error('down'); return inventory; } });
    render(<PharmacyHome me={meFor('pharmacist')} />);
    const retry = await screen.findByRole('button', { name: 'Try again' });
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByRole('table', { name: /Refills by medication/ })).toBeTruthy();
  });
});

describe('coordinator home', () => {
  const careTeam = {
    patients: [
      { ...LEAKED, patient_id: 'p1', mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', email: 'ana@example.test',
        address_city: 'Austin', address_state: 'TX', address_zip: '78701',
        upcoming_visits: [{ recommendation_id: 'r-9', visit_type: 'telehealth', status: 'pending', window_start: '2026-12-02', window_end: '2026-12-09', visit_date: null }] },
      { ...LEAKED, patient_id: 'p2', mrn: 'PC-0000002', first_name: 'Ben', last_name: 'Ortiz', email: 'ben@example.test',
        address_city: 'Dallas', address_state: 'TX', address_zip: '75201',
        upcoming_visits: [{ recommendation_id: 'r-1', visit_type: 'follow_up', status: 'approved', window_start: '2026-12-01', window_end: '2026-12-08', visit_date: null }] },
      { ...LEAKED, patient_id: 'p3', mrn: 'PC-0000003', first_name: 'Cara', last_name: 'Ng', email: 'cara@example.test',
        address_city: 'Waco', address_state: 'TX', address_zip: '76701', upcoming_visits: [] },
    ],
  };

  beforeEach(() => { resetMe(); signIn('coordinator'); });

  it('lists visits that need a date first and never shows clinical fields', async () => {
    stubFetch({ '/schedule/care-team': careTeam });
    const view = render(<CoordinatorHome me={meFor('coordinator')} />);

    const visits = await screen.findByRole('table', { name: /Upcoming visits/ });
    const status = within(visits).getAllByRole('row').slice(1).map(r => within(r).getAllByRole('cell')[0].textContent);
    expect(status).toEqual(['Needs a date', 'Awaiting approval']);
    const contacts = screen.getByRole('table', { name: 'Contact details for your care team' });
    expect(within(contacts).getAllByRole('rowheader').map(c => c.textContent)).toEqual(['Ana Lee', 'Ben Ortiz', 'Cara Ng']);

    expect(view.container.textContent).not.toMatch(/LEAK/);
    await expectNoAxeViolations(view.container);
  });

  it('books a date with the submit enabled at rest, and keeps the row in place', async () => {
    const fetchMock = stubFetch({ '/schedule/care-team': careTeam, '/schedule/r-1/visit-date': { visit_date: '2026-12-03' } });
    render(<CoordinatorHome me={meFor('coordinator')} />);

    const book = await screen.findByRole('button', { name: 'Book the follow up visit for MRN PC-0000002' });
    expect((book as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(screen.getByLabelText('Date for the follow up visit for MRN PC-0000002'), { target: { value: '2026-12-03' } });
    fireEvent.click(book);

    expect(await screen.findByText('Booked for 2026-12-03')).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([
      { path: '/schedule/r-1/visit-date', method: 'POST', body: { visit_date: '2026-12-03' } },
    ]);
    const visits = screen.getByRole('table', { name: /Upcoming visits/ });
    await waitFor(() => expect(within(visits).getAllByRole('rowheader')[0].textContent).toContain('Ben Ortiz'));
    expect(within(visits).getByText('Booked')).toBeTruthy();
  });

  it('asks for a date instead of disabling the button', async () => {
    const fetchMock = stubFetch({ '/schedule/care-team': careTeam });
    render(<CoordinatorHome me={meFor('coordinator')} />);
    fireEvent.change(await screen.findByLabelText('Date for the follow up visit for MRN PC-0000002'), { target: { value: '' } });
    fireEvent.click(screen.getByRole('button', { name: 'Book the follow up visit for MRN PC-0000002' }));
    expect((await screen.findByRole('alert')).textContent).toContain('Enter a visit date.');
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);
  });

  it('leaves the booking controls out without schedule_visits', async () => {
    stubFetch({ '/schedule/care-team': careTeam });
    const me = { ...meFor('coordinator'), permissions: meFor('coordinator').permissions.filter(p => p !== 'schedule_visits') };
    render(<CoordinatorHome me={me} />);
    await screen.findByRole('table', { name: /Upcoming visits/ });
    expect(screen.queryByRole('button', { name: /^(Book|Move) the/ })).toBeNull();
  });
});
