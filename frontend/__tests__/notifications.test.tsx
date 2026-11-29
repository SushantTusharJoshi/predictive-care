import { beforeEach, describe, expect, it } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import NotificationsPage from '../app/notifications/page';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// /notifications: a patient's email reminder choices. Other roles get the shared denied state and read nothing.

beforeEach(() => { resetMe(); localStorage.clear(); });

describe('email reminders page', () => {
  it('shows the patient both choices with the shell, and saves a change', async () => {
    signIn('patient');
    const fetchMock = stubFetch({
      '/auth/me': meFor('patient', 'patient1'),
      '/notifications/preferences': (init?: RequestInit) => init?.method === 'PUT'
        ? { appointment_emails: true, dose_emails: true }
        : { appointment_emails: true, dose_emails: false },
    });
    const { container } = render(<NotificationsPage />);

    const dose = await screen.findByRole('checkbox', { name: /Dose reminders/ }) as HTMLInputElement;
    expect(dose.checked).toBe(false);
    expect((screen.getByRole('checkbox', { name: /Visit reminders/ }) as HTMLInputElement).checked).toBe(true);
    expect(screen.getByRole('heading', { level: 1, name: 'Email reminders' })).toBeTruthy();
    expect(screen.getByRole('navigation', { name: 'Main' })).toBeTruthy();
    await expectNoAxeViolations(container);

    fireEvent.click(dose);
    expect(await screen.findByText('Saved.')).toBeTruthy();
    expect(dose.checked).toBe(true);
    expect(calls(fetchMock)).toContainEqual({ path: '/notifications/preferences', method: 'PUT', body: { dose_emails: true } });
  });

  it('says what broke when the settings cannot load, and retries', async () => {
    signIn('patient');
    let fail = true;
    const fetchMock = stubFetch({});
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const path = new URL(String(input)).pathname;
      if (path === '/notifications/preferences' && !fail) {
        return new Response(JSON.stringify({ appointment_emails: true, dose_emails: false }), { status: 200 });
      }
      return new Response('boom', { status: 500 });
    });
    render(<NotificationsPage />);
    expect(await screen.findByText('Your email settings could not be loaded.')).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('checkbox', { name: /Dose reminders/ })).toBeTruthy();
  });

  it('gives other roles the denied state and never reads the preferences', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({ '/auth/me': meFor('nurse'), '/notifications/preferences': {} });
    render(<NotificationsPage />);
    expect(await screen.findByRole('heading', { level: 1, name: 'Not available for your role' })).toBeTruthy();
    await waitFor(() => expect(calls(fetchMock).length).toBeGreaterThan(0));
    expect(calls(fetchMock).map(c => c.path)).not.toContain('/notifications/preferences');
  });
});
