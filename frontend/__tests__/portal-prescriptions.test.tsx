import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientPrescriptions from '../components/portal/PatientPrescriptions';
import PrescriptionQueue from '../components/portal/PrescriptionQueue';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// A patient sends a photo of a new prescription; a pharmacist confirms (medicine and reminders added) or rejects
// it with a reason. The patient card has four data states; the queue shows decisions only with the permission.

const PENDING = { id: 3, fields: { drug_name: 'metformin', strength: '500 mg', frequency: 'twice_daily' },
  status: 'pending', status_text: 'waiting for your pharmacist', reject_reason: null, reminder_times: [], created_at: '2026-11-29T09:00:00' };
const CONFIRMED = { ...PENDING, id: 2, fields: { drug_name: 'lisinopril', strength: '10 mg', frequency: 'once_daily' },
  status: 'confirmed', status_text: 'confirmed', reminder_times: ['08:00'] };
const REJECTED = { ...PENDING, id: 1, fields: { drug_name: 'warfarin' }, status: 'rejected', status_text: 'not accepted',
  reject_reason: 'The photo is blurred, please send a new one' };

function png(name = 'rx.png', type = 'image/png') {
  return new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], name, { type });
}

describe('patient: add a new prescription', () => {
  beforeEach(() => { resetMe(); signIn('patient'); });

  it('shows each status in plain words', async () => {
    stubFetch({ '/patients/me/prescriptions': { uploads: [PENDING, CONFIRMED, REJECTED] } });
    const view = render(<PatientPrescriptions />);
    expect(await screen.findByText('Waiting for your pharmacist')).toBeTruthy();
    expect(screen.getByText('Reminder at 8:00 AM')).toBeTruthy();
    expect(screen.getByText('Not accepted')).toBeTruthy();
    expect(screen.getByText('Reason: The photo is blurred, please send a new one')).toBeTruthy();
    expect(screen.getByLabelText(/Photo of your prescription/)).toBeTruthy();
    await expectNoAxeViolations(view.container);
  });

  it('shows an empty state, and a retry when the list fails', async () => {
    let fail = true;
    stubFetch({ '/patients/me/prescriptions': () => { if (fail) throw new Error('down'); return { uploads: [] }; } });
    render(<PatientPrescriptions />);
    const retry = await screen.findByRole('button', { name: 'Try again' });
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByText('No prescriptions sent yet.')).toBeTruthy();
  });

  it('sends the photo as the request body and says it waits for the pharmacist', async () => {
    const fetchMock = stubFetch({ '/patients/me/prescriptions': (init?: RequestInit) => (
      init?.method === 'POST' ? PENDING : { uploads: [] }) });
    render(<PatientPrescriptions />);
    await screen.findByText('No prescriptions sent yet.');
    const file = png();
    fireEvent.change(screen.getByLabelText(/Photo of your prescription/), { target: { files: [file] } });
    fireEvent.click(screen.getByRole('button', { name: 'Send to my pharmacist' }));

    expect(await screen.findByText('Sent. Waiting for your pharmacist.')).toBeTruthy();
    expect(screen.getByText(/We read: Metformin, 500 mg, twice a day/)).toBeTruthy();
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!;
    expect(new URL(String(post[0])).pathname).toBe('/patients/me/prescriptions');
    expect(post[1]!.body).toBe(file);
    expect((post[1]!.headers as Record<string, string>)['Content-Type']).toBe('image/png');
  });

  it('refuses a file that is not a PNG or JPEG before sending it', async () => {
    const fetchMock = stubFetch({ '/patients/me/prescriptions': { uploads: [] } });
    render(<PatientPrescriptions />);
    await screen.findByText('No prescriptions sent yet.');
    fireEvent.change(screen.getByLabelText(/Photo of your prescription/), { target: { files: [png('rx.pdf', 'application/pdf')] } });
    fireEvent.click(screen.getByRole('button', { name: 'Send to my pharmacist' }));
    const summary = await screen.findByRole('alert', { name: 'There is a problem' });
    expect(within(summary).getByRole('link', { name: 'Choose a PNG or JPEG photo.' }).getAttribute('href')).toBe('#rx-photo');
    expect(screen.getByLabelText(/Photo of your prescription/).getAttribute('aria-invalid')).toBe('true');
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);
  });
});

describe('pharmacist: prescriptions from patients', () => {
  const row = { id: 7, patient_id: 'p1', mrn: 'PC-0000001', patient_name: 'Ana Lee', label: 'valid', needs_review: false,
    flagged: false, created_at: '2026-11-29T09:00:00',
    fields: { drug_name: 'metformin', strength: '500 mg', dose: '1 tablet', frequency: 'twice_daily' } };

  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('confirms in a dialog naming the patient and medicine, then removes the row', async () => {
    const fetchMock = stubFetch({ '/prescriptions/patient-uploads': { uploads: [row] },
      '/prescriptions/patient-uploads/7/confirm': { status: 'confirmed', reminder_times: ['08:00', '20:00'] } });
    const view = render(<PrescriptionQueue me={meFor('pharmacist')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm Metformin for Ana Lee' }));
    const dialog = screen.getByRole('dialog', { name: 'Confirm Metformin for Ana Lee' });
    await expectNoAxeViolations(view.baseElement as HTMLElement);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and add reminders' }));

    expect(await screen.findByText(/Confirmed. Ana Lee now has metformin with reminders at 08:00 and 20:00/)).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([
      { path: '/prescriptions/patient-uploads/7/confirm', method: 'POST', body: { checked_flags: false } }]);
    expect(await screen.findByText('No prescriptions waiting')).toBeTruthy();
  });

  it('asks for the checked box on a flagged prescription before sending', async () => {
    const fetchMock = stubFetch({ '/prescriptions/patient-uploads': { uploads: [{ ...row, label: 'unsafe_dose', flagged: true }] },
      '/prescriptions/patient-uploads/7/confirm': { status: 'confirmed', reminder_times: ['08:00'] } });
    render(<PrescriptionQueue me={meFor('pharmacist')} />);
    expect(await screen.findByText('Check: dose above limit')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Metformin for Ana Lee' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('How often'), { target: { value: 'once_daily' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and add reminders' }));
    expect(await within(dialog).findByText('Tick the box to say you checked the flagged items.')).toBeTruthy();
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);

    fireEvent.click(within(dialog).getByLabelText('I checked the flagged items'));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm and add reminders' }));
    await waitFor(() => expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([
      { path: '/prescriptions/patient-uploads/7/confirm', method: 'POST',
        body: { checked_flags: true, frequency: 'once_daily' } }]));
  });

  it('declines with a reason the patient will read', async () => {
    const fetchMock = stubFetch({ '/prescriptions/patient-uploads': { uploads: [row] },
      '/prescriptions/patient-uploads/7/reject': { status: 'rejected' } });
    render(<PrescriptionQueue me={meFor('pharmacist')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Decline Metformin for Ana Lee' }));
    const dialog = screen.getByRole('dialog', { name: 'Decline Metformin for Ana Lee' });
    fireEvent.change(within(dialog).getByLabelText('Reason for the patient'), { target: { value: 'Out of date, ask your doctor' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Decline prescription' }));
    expect(await screen.findByText('Declined. Ana Lee will see your reason.')).toBeTruthy();
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([
      { path: '/prescriptions/patient-uploads/7/reject', method: 'POST', body: { reason: 'Out of date, ask your doctor' } }]);
  });

  it('leaves the decision controls out without review_patient_prescriptions', async () => {
    stubFetch({ '/prescriptions/patient-uploads': { uploads: [row] } });
    const me = { ...meFor('pharmacist'), permissions: meFor('pharmacist').permissions.filter(p => p !== 'review_patient_prescriptions') };
    render(<PrescriptionQueue me={me} />);
    await screen.findByText('Ana Lee');
    expect(screen.queryByRole('button', { name: /Confirm|Decline/ })).toBeNull();
    expect(screen.queryByText('Decision')).toBeNull();
  });
});
