import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import CaregiverHome, { youEnded } from '../components/portal/CaregiverHome';
import { AcceptCaregiverForm } from '../app/caregiver/accept/AcceptForm';
import { resetMe } from '../lib/session';
import { calls, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// FR-3.3.5 follow-ups: a real caregiver ends its own access after a confirmation (the demo caregiver only looks), and
// a caregiver who forgot its account password at accept is pointed to the shared reset page.

const PID = '00000000-0000-4000-8000-0000000000c1';
const SUMMARY = {
  patient_id: PID,
  reminders: [],
  adherence: { as_of: null, rate_7d: null, rate_30d: null, rate_90d: null, by_medication: [] },
  upcoming_visits: [],
};
const ANA = { link_id: 'l-1', patient_id: PID, first_name: 'Ana' };

beforeEach(() => resetMe());

describe('caregiver ends its own access', () => {
  it('asks first, then ends the link and says so', async () => {
    signIn('caregiver');
    let ended = false;
    const fetchMock = stubFetch({
      '/patients/me/caregiving': () => ({ patients: ended ? [] : [ANA], can_end: true }),
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
      '/patients/me/caregiving/l-1/end': () => { ended = true; return { status: 'ended', id: 'l-1' }; },
    });
    const { container } = render(<CaregiverHome />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop seeing Ana’s reminders' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog.textContent).toContain('You will no longer see Ana’s reminders');
    expect(calls(fetchMock).some(c => c.method === 'POST')).toBe(false);
    fireEvent.click(within(dialog).getByRole('button', { name: 'Stop seeing reminders' }));
    await screen.findByText(youEnded('Ana'));
    expect(calls(fetchMock).filter(c => c.method === 'POST'))
      .toEqual([{ path: '/patients/me/caregiving/l-1/end', method: 'POST', body: undefined }]);
    expect(screen.getByText('No one has shared their reminders with you.')).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('ending one of two people names that person and keeps the other one', async () => {
    signIn('caregiver');
    const BEN = { link_id: 'l-2', patient_id: 'pid-ben', first_name: 'Ben' };
    let ended = false;
    stubFetch({
      '/patients/me/caregiving': () => ({ patients: ended ? [BEN] : [ANA, BEN], can_end: true }),
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
      '/patients/pid-ben/caregiver-summary': { ...SUMMARY, patient_id: 'pid-ben' },
      '/patients/me/caregiving/l-1/end': () => { ended = true; return { status: 'ended', id: 'l-1' }; },
    });
    render(<CaregiverHome />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop seeing Ana’s reminders' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Stop seeing reminders' }));
    await screen.findByText(youEnded('Ana'));
    expect(await screen.findByText(/What Ben shared with you/)).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Stop seeing Ben’s reminders' })).toBeTruthy();
  });

  it('no end control once the patient has already removed access', async () => {
    signIn('caregiver');
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const p = new URL(String(input)).pathname;
      if (p === '/patients/me/caregiving') return new Response(JSON.stringify({ patients: [ANA], can_end: true }), { status: 200 });
      return new Response(JSON.stringify({ detail: 'no' }), { status: 403 });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<CaregiverHome />);
    await screen.findByText(/no longer have access/);
    expect(screen.queryByRole('button', { name: /Stop seeing/ })).toBeNull();
  });

  it('cancel keeps access and sends nothing', async () => {
    signIn('caregiver');
    const fetchMock = stubFetch({
      '/patients/me/caregiving': { patients: [ANA], can_end: true },
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
    });
    render(<CaregiverHome />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop seeing Ana’s reminders' }));
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(calls(fetchMock).filter(c => c.method === 'POST')).toEqual([]);
  });

  it('says so when ending fails, and keeps the page', async () => {
    signIn('caregiver');
    stubFetch({
      '/patients/me/caregiving': { patients: [ANA], can_end: true },
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
    });
    render(<CaregiverHome />);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop seeing Ana’s reminders' }));
    // no route for the end call in the stub: it answers 404
    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Stop seeing reminders' }));
    await screen.findByText('We could not stop your access. Try again in a moment.');
    expect(screen.getByText(/What Ana shared with you/)).toBeTruthy();
  });

  it('the shared demo caregiver gets no end control', async () => {
    signIn('caregiver');
    stubFetch({
      '/patients/me/caregiving': { patients: [ANA], can_end: false },
      [`/patients/${PID}/caregiver-summary`]: SUMMARY,
    });
    render(<CaregiverHome />);
    await screen.findByText(/What Ana shared with you/);
    expect(screen.queryByRole('button', { name: /Stop seeing/ })).toBeNull();
  });
});

// Layout shift (browser audit CLS): the end card used to show under the loading placeholder and was pushed down
// when the summary cards arrived. It shows once the summary has loaded (or failed), below the cards.
describe('caregiver end card waits for the summary', () => {
  function pendingSummary(status = 200) {
    let release: () => void = () => {};
    const gate = new Promise<void>(done => { release = done; });
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const p = new URL(String(input)).pathname;
      if (p === '/patients/me/caregiving') return new Response(JSON.stringify({ patients: [ANA], can_end: true }), { status: 200 });
      await gate;
      return new Response(JSON.stringify(status === 200 ? SUMMARY : { detail: 'down' }), { status });
    }));
    return () => release();
  }

  it('no end card while the summary loads; it appears below the cards once loaded', async () => {
    signIn('caregiver');
    const release = pendingSummary();
    render(<CaregiverHome />);
    await screen.findByText('Loading reminders');
    expect(screen.queryByRole('button', { name: /Stop seeing/ })).toBeNull();
    release();
    const button = await screen.findByRole('button', { name: 'Stop seeing Ana’s reminders' });
    const visits = screen.getByText('Upcoming visits');
    expect(visits.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('the end card still shows when the summary fails to load', async () => {
    signIn('caregiver');
    const release = pendingSummary(500);
    render(<CaregiverHome />);
    await screen.findByText('Loading reminders');
    expect(screen.queryByRole('button', { name: /Stop seeing/ })).toBeNull();
    release();
    await screen.findByText('We could not load this page. Try again in a moment.');
    expect(screen.getByRole('button', { name: 'Stop seeing Ana’s reminders' })).toBeTruthy();
  });
});

describe('caregiver password reset link at accept', () => {
  const TOKEN = 'tok_0123456789abcdefghijklmnop';
  const PASSWORD = 'a long caregiver password';

  function fill() {
    fireEvent.change(screen.getByLabelText(/^Password/), { target: { value: PASSWORD } });
    fireEvent.change(screen.getByLabelText('Repeat the password'), { target: { value: PASSWORD } });
  }

  it('shows the reset link only after a wrong account password', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ status: 'wrong_password',
      message: "This address already has a caregiver account. Enter that account's password to add this patient." }),
    { status: 400 })));
    render(<AcceptCaregiverForm token={TOKEN} />);
    expect(screen.queryByRole('link', { name: /Forgot/ })).toBeNull();
    fill();
    fireEvent.click(screen.getByRole('button', { name: 'Accept invitation' }));
    const link = await screen.findByRole('link', { name: 'Forgot your caregiver account password?' });
    expect(link.getAttribute('href')).toBe('/reset-password');
  });

  it('no reset link for an expired invitation', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ status: 'invalid_or_expired',
      message: 'This invitation is invalid or has expired. Ask the patient for a new one.' }), { status: 400 })));
    render(<AcceptCaregiverForm token={TOKEN} />);
    fill();
    fireEvent.click(screen.getByRole('button', { name: 'Accept invitation' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('invalid or has expired'));
    expect(screen.queryByRole('link', { name: /Forgot/ })).toBeNull();
  });
});
