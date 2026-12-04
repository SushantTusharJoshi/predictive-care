import { Suspense } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import { WearablesSection } from '../components/clinical/Wearables';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

vi.mock('../components/Nav', () => ({ default: () => null }));

// NFR-4.2.1: the clinician patient page's wearables card (backend/app/routers/wearables.py). Every value is from the
// simulated clinic and is labelled so; the de-identified admin gets the summary only.

const PATH = '/patients/p1/wearables';
const DEVICE = 'Simulated wearable feed (no real device is connected)';
const FULL = {
  label: 'Simulated wearable data', days: 30, simulated: true, patient_id: 'p1',
  sources: [{ source: 'simulated', device: DEVICE }],
  summary: { days_with_data: 2, mean_steps: 5000, mean_resting_hr: 68, mean_sleep_hours: 7 },
  readings: [
    { day: '2026-12-01', steps: 4000, resting_hr: 70, sleep_hours: 6.5, source: 'simulated', simulated: true },
    { day: '2026-12-02', steps: 6000, resting_hr: 66, sleep_hours: 7.5, source: 'simulated', simulated: true },
  ],
};

function urls(fetchMock: ReturnType<typeof stubFetch>) {
  return fetchMock.mock.calls.map(([input]) => new URL(String(input)));
}

beforeEach(() => { vi.unstubAllGlobals(); resetMe(); signIn('physician'); });

describe('simulated wearable data on the clinician patient page', () => {
  it('labels the card, every row and the device source as simulated, newest first', async () => {
    const fetchMock = stubFetch({ [PATH]: FULL });
    const { container } = render(<WearablesSection patientId="p1" />);
    const table = await screen.findByRole('table');
    expect(screen.getByRole('heading', { name: 'Simulated wearable data' })).toBeTruthy();
    expect(screen.getByText(new RegExp(`Device source: ${DEVICE.replace(/[()]/g, '\\$&')}`))).toBeTruthy();
    const rows = within(table).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('Dec 2, 2026');
    expect(rows[0].textContent).toContain('6,000');
    expect(rows[0].textContent).toContain('66 bpm');
    expect(rows[0].textContent).toContain('7.5 h');
    expect(rows.every(r => r.querySelector('[data-simulated="true"]'))).toBe(true);
    expect(screen.getByText('5,000')).toBeTruthy();
    expect(urls(fetchMock)[0].searchParams.get('days')).toBe('30');
    await expectNoAxeViolations(container);
  });

  it('switches to the last 90 days', async () => {
    const fetchMock = stubFetch({ [PATH]: FULL });
    render(<WearablesSection patientId="p1" />);
    await screen.findByRole('table');
    const ninety = screen.getByRole('button', { name: 'Last 90 days' });
    expect(ninety.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(ninety);
    await waitFor(() => expect(urls(fetchMock).some(u => u.searchParams.get('days') === '90')).toBe(true));
    expect(screen.getByRole('button', { name: 'Last 90 days' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('shows the de-identified admin the summary only, with no dates', async () => {
    signIn('admin');
    const { readings: _r, patient_id: _p, ...summaryOnly } = FULL;
    stubFetch({ '/patients/PC-0000042/wearables': { ...summaryOnly, mrn: 'PC-0000042' } });
    render(<WearablesSection patientId="PC-0000042" />);
    expect(await screen.findByText('Daily readings and dates are not shown in the de-identified view.')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByText(/Dec \d, 2026/)).toBeNull();
    expect(screen.getByText('Simulated')).toBeTruthy();
  });

  it('says so when the patient has no wearable', async () => {
    stubFetch({ [PATH]: { ...FULL, readings: [], summary: { days_with_data: 0 } } });
    render(<WearablesSection patientId="p1" />);
    expect(await screen.findByText('No wearable data for this patient in this window.')).toBeTruthy();
  });

  it('offers a retry when the request fails', async () => {
    stubFetch({});
    render(<WearablesSection patientId="p1" />);
    expect(await screen.findByText('The wearable data could not be loaded.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
  });
});

describe('the Wearables tab on the patient page', () => {
  const DETAIL = { patient_id: 'p1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'x' };

  async function openRecord(role: string) {
    signIn(role);
    stubResizeObserver();
    const fetchMock = stubFetch({ '/auth/me': meFor(role), '/patients/p1': DETAIL, [PATH]: FULL });
    await act(async () => {
      render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'p1' })} /></Suspense>);
    });
    await screen.findByRole('heading', { level: 1 });
    return fetchMock;
  }

  const wearableCalls = (fetchMock: ReturnType<typeof stubFetch>) => urls(fetchMock).filter(u => u.pathname === PATH);

  it.each(['physician', 'nurse'])('is offered to the %s and fetches only once opened', async role => {
    const fetchMock = await openRecord(role);
    const tab = await screen.findByRole('tab', { name: 'Wearables (simulated)' });
    expect(wearableCalls(fetchMock)).toHaveLength(0);
    fireEvent.click(tab);
    expect(await screen.findByRole('heading', { name: 'Simulated wearable data' })).toBeTruthy();
    expect(wearableCalls(fetchMock)).toHaveLength(1);
  });

  it.each(['pharmacist', 'coordinator'])('is not offered to the %s', async role => {
    const fetchMock = await openRecord(role);
    expect(screen.queryByRole('tab', { name: 'Wearables (simulated)' })).toBeNull();
    expect(wearableCalls(fetchMock)).toHaveLength(0);
  });
});
