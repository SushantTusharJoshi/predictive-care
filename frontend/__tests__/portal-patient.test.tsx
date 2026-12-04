import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PatientHome from '../components/portal/PatientHome';
import PatientPortalPage from '../app/portal/patient/page';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// PC-R1 patient portal: the home reads only GET /patients/me, the patient's own prescription uploads
// (GET /patients/me/prescriptions) and its own caregiver links (GET /patients/me/caregivers, FR-3.3.5)
// (GET /patients/me/prescriptions), so no other patient is reachable from it.

const OWN_ID = '00000000-0000-0000-0000-0000000000a1';
const RECORD = {
  patient_id: OWN_ID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61,
  medications: [{ medication_id: 'm1', medication_name: 'metformin', dosage: '500mg', frequency: 'twice_daily',
    active: true, reminder_time_1: '08:00', reminder_time_2: '20:00' }],
  adherence_summary: [{ medication_name: 'metformin', adherence_pct: 82 }],
  recent_adherence: [],
  upcoming_visits: [{ recommendation_id: 'r1', visit_type: 'follow_up', window_start: '2026-12-01',
    window_end: '2026-12-10', status: 'approved', visit_date: '2026-12-04' }],
  visibility: 'self',
};

beforeEach(() => { resetMe(); stubResizeObserver(); });

describe('patient home', () => {
  it('calls GET /patients/me, its own prescription uploads and its own caregiver links, nothing else', async () => {
    signIn('patient');
    const fetchMock = stubFetch({ '/patients/me': RECORD, '/patients/me/prescriptions': { uploads: [] } });
    render(<PatientHome />);

    expect((await screen.findByTestId('own-mrn')).textContent).toBe('PC-0000001');
    await screen.findByText('No prescriptions sent yet.');
    expect(calls(fetchMock)).toEqual([
      { path: '/patients/me', method: 'GET', body: undefined },
      { path: '/patients/me/prescriptions', method: 'GET', body: undefined },
      { path: '/patients/me/caregivers', method: 'GET', body: undefined },
    ]);
    expect(screen.getByText('82% of doses taken', { exact: false })).toBeTruthy();
    expect(screen.getByText('Friday, December 4, 2026')).toBeTruthy();
  });

  it('answers a dose reminder on the own record only, then shows the updated taken and not-taken counts', async () => {
    signIn('patient');
    // the record before and after the answer: one more dose taken
    let taken = 41;
    const fetchMock = stubFetch({
      '/patients/me': () => ({ ...RECORD, adherence_summary: [{ medication_name: 'metformin', adherence_pct: 82,
        taken_count: taken, total_events: taken + 9 }] }),
      '/patients/me/prescriptions': { uploads: [] },
      [`/patients/${OWN_ID}/respond`]: () => { taken += 1; return { status: 'recorded', taken: true }; },
    });
    render(<PatientHome />);
    expect(await screen.findByText('41 taken, 9 not taken', { exact: false })).toBeTruthy();
    await screen.findByText('No prescriptions sent yet.');
    fireEvent.click(await screen.findByRole('button', { name: 'Taken: metformin' }));

    expect(await screen.findByText('Recorded: Taken')).toBeTruthy();
    expect(await screen.findByText('42 taken, 9 not taken', { exact: false })).toBeTruthy();
    expect(calls(fetchMock)).toEqual([
      { path: '/patients/me', method: 'GET', body: undefined },
      { path: '/patients/me/prescriptions', method: 'GET', body: undefined },
      { path: '/patients/me/caregivers', method: 'GET', body: undefined },
      { path: `/patients/${OWN_ID}/respond`, method: 'POST', body: { medication_name: 'metformin', response: 'YES' } },
      { path: '/patients/me', method: 'GET', body: undefined },
    ]);
    // the patient never sees a reliability score
    expect(screen.queryByText(/reliab|consistent/i)).toBeNull();
  });

  it('shows a reminder line for every active medicine, also one with no time set', async () => {
    signIn('patient');
    stubFetch({ '/patients/me': { ...RECORD, medications: [...RECORD.medications,
      { medication_id: 'm2', medication_name: 'lisinopril', dosage: '10mg', frequency: 'once_daily', active: true }] } });
    render(<PatientHome />);
    expect(await screen.findByText('Reminder at 8:00 AM and 8:00 PM')).toBeTruthy();
    expect(screen.getByText('No reminder time set yet. Your care team can add one.')).toBeTruthy();
  });

  it('the whole page reads only the account and the own record', async () => {
    signIn('patient');
    const fetchMock = stubFetch({ '/auth/me': meFor('patient', 'patient1'), '/patients/me': RECORD,
      '/patients/me/prescriptions': { uploads: [] } });
    render(<PatientPortalPage />);

    await screen.findByTestId('own-mrn');
    await screen.findByText('No prescriptions sent yet.');
    const paths = new Set(calls(fetchMock).map(c => c.path));
    expect(paths).toEqual(new Set(['/auth/me', '/patients/me', '/patients/me/prescriptions',
      '/patients/me/caregivers']));
  });

  it('shows a message, not an error, when the server refuses', async () => {
    signIn('patient');
    stubFetch({});
    const fetchMock = (globalThis.fetch as any);
    fetchMock.mockImplementation(async () => new Response('forbidden', { status: 403 }));
    render(<PatientHome />);
    expect(await screen.findByText('This information is not available for your role.')).toBeTruthy();
  });

  it('keeps other roles off the patient page', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({ '/auth/me': meFor('nurse'), '/patients/me': RECORD });
    render(<PatientPortalPage />);
    expect(await screen.findByText('This page is not available for your role.', { exact: false })).toBeTruthy();
    await waitFor(() => expect(calls(fetchMock).map(c => c.path)).not.toContain('/patients/me'));
  });
});

// A sign-up patient: only what they entered, no clinical rows yet.
const NEW_RECORD = {
  patient_id: OWN_ID, mrn: 'PC-0000042', first_name: 'Jordan', last_name: '', age: null,
  medications: [], adherence_summary: [], recent_adherence: [], upcoming_visits: [], visibility: 'self',
};

describe('patient home welcome and empty states', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it('welcomes the person by the first name they entered and never logs it', async () => {
    const spies = (['log', 'info', 'warn', 'error', 'debug'] as const).map(k => vi.spyOn(console, k));
    signIn('patient');
    stubFetch({ '/patients/me': NEW_RECORD });
    render(<PatientHome />);

    expect((await screen.findByTestId('welcome')).textContent).toBe('Welcome, Jordan');
    for (const spy of spies) {
      for (const args of spy.mock.calls) expect(JSON.stringify(args)).not.toContain('Jordan');
    }
  });

  it('says just Welcome when no first name was given', async () => {
    signIn('patient');
    stubFetch({ '/patients/me': { ...NEW_RECORD, first_name: '' } });
    render(<PatientHome />);
    expect((await screen.findByTestId('welcome')).textContent).toBe('Welcome');
  });

  it('shows the empty states for a record with no data yet', async () => {
    signIn('patient');
    stubFetch({ '/patients/me': NEW_RECORD });
    render(<PatientHome />);

    expect(await screen.findByText('No medications on file yet.')).toBeTruthy();
    expect(screen.getByText('No adherence data yet.')).toBeTruthy();
    expect(screen.getByText('No visits scheduled.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Taken:/ })).toBeNull();
  });

  it('shows no empty states when the record has data', async () => {
    signIn('patient');
    stubFetch({ '/patients/me': RECORD });
    render(<PatientHome />);

    expect((await screen.findByTestId('welcome')).textContent).toBe('Welcome, Ana');
    expect(screen.queryByText('No medications on file yet.')).toBeNull();
    expect(screen.queryByText('No adherence data yet.')).toBeNull();
    expect(screen.queryByText('No visits scheduled.')).toBeNull();
  });
});

describe('patient home in plain language', () => {
  it('reads each dose, reminder time, visit and adherence figure in plain words, with no axe violations', async () => {
    signIn('patient');
    stubFetch({ '/patients/me': {
      ...RECORD,
      adherence_summary: [{ medication_name: 'metformin', adherence_pct: 82, taken_count: 41, total_events: 50,
        first_event: '2026-10-01' }],
    } });
    const { container } = render(<PatientHome />);

    expect((await screen.findAllByText('500 mg, twice a day')).length).toBe(2); // today's doses and all medicines
    expect(screen.getByText('Reminder at 8:00 AM and 8:00 PM')).toBeTruthy();
    expect(screen.getByText('Follow-up visit')).toBeTruthy();
    expect(screen.getByText('41 taken, 9 not taken since October 1, 2026', { exact: false })).toBeTruthy();
    expect(screen.getAllByRole('heading', { level: 3, name: 'Metformin' }).length).toBe(2);
    await expectNoAxeViolations(container);
  });

  it('shows a loading state, then on a failure says what broke and retries', async () => {
    signIn('patient');
    let fail = true;
    const fetchMock = stubFetch({});
    fetchMock.mockImplementation(async () => fail
      ? new Response('boom', { status: 500 })
      : new Response(JSON.stringify(RECORD), { status: 200, headers: { 'Content-Type': 'application/json' } }));
    render(<PatientHome />);
    expect(screen.getByText('Loading your record...')).toBeTruthy();

    expect(await screen.findByText('Your record is not available right now.')).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect((await screen.findByTestId('own-mrn')).textContent).toBe('PC-0000001');
  });
});

// FR-3.2.2: "Not taken" carries the optional reason; "Remind me later" says when the next reminder comes
describe('dose answer details', () => {
  it('sends the reason with a Not taken answer and tells the patient when a snooze reminds again', async () => {
    resetMe();
    signIn('patient');
    const fetchMock = stubFetch({
      '/patients/me': { ...RECORD, adherence_summary: [] },
      '/patients/me/prescriptions': { uploads: [] },
      [`/patients/${OWN_ID}/respond`]: (init?: RequestInit) => (JSON.parse(String(init?.body)).response === 'SNOOZE'
        ? { status: 'snoozed', taken: false, remind_in_minutes: 10 } : { status: 'recorded', taken: false }),
    });
    render(<PatientHome />);
    fireEvent.change(await screen.findByLabelText(/If you did not take metformin, why\?/), { target: { value: 'Felt dizzy' } });
    fireEvent.click(screen.getByRole('button', { name: 'Not taken: metformin' }));
    expect(await screen.findByText('Recorded: Not taken')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Remind me later: metformin' }));
    expect(await screen.findByText('Recorded: Remind me later. We will remind you again in 10 minutes.')).toBeTruthy();
    const posts = calls(fetchMock).filter(c => c.method === 'POST').map(c => c.body);
    expect(posts).toEqual([
      { medication_name: 'metformin', response: 'NO', reason: 'Felt dizzy' },
      { medication_name: 'metformin', response: 'SNOOZE' },
    ]);
  });

  it('shows the snooze re-reminder time in the same clock as the dose times', async () => {
    resetMe();
    signIn('patient');
    stubFetch({
      '/patients/me': { ...RECORD, adherence_summary: [] },
      '/patients/me/prescriptions': { uploads: [] },
      // the API sends remind_at_time in NOTIFY_TIMEZONE, the clock the reminder_time values are in
      [`/patients/${OWN_ID}/respond`]: { status: 'snoozed', taken: false, remind_in_minutes: 10, remind_at_time: '08:05',
        remind_at: '2026-12-03T13:05:00+00:00' },
    });
    render(<PatientHome />);
    fireEvent.click(await screen.findByRole('button', { name: 'Remind me later: metformin' }));
    expect(await screen.findByText('Recorded: Remind me later. We will remind you again in 10 minutes, at 8:05 AM.'))
      .toBeTruthy();
    expect(screen.queryByText(/1:05 PM/)).toBeNull();
  });
});
