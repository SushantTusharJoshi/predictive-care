import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { RemindersSection } from '../components/clinical/PatientSections';
import { expectNoAxeViolations } from './helpers/axe';

// The Reminders tab builds "Taken, last 7 days" and "Missed on" from the same dose reports as the Adherence tab, so the
// simulated ones carry the same "Simulated" label (the server flags them: get_medication_reminders in
// backend/app/data/database_pg.py).

const reminders = {
  medications: [
    { medication_id: 'm-1', medication_name: 'metformin', dosage: '500 mg', frequency: 'daily', recent_rate: 33.3,
      reminder_timeline: { due_time: '08:00', warning_15min: '07:45', warning_5min: '07:55' },
      recent_adherence: [
        { event_date: '2026-11-28', taken: true, simulated: true },
        { event_date: '2026-11-29', taken: false, simulated: true },
        { event_date: '2026-11-30', taken: false, simulated: false },
      ] },
    { medication_id: 'm-2', medication_name: 'lisinopril', dosage: '10 mg', frequency: 'daily', recent_rate: 50,
      reminder_timeline: { due_time: '09:00', warning_15min: '08:45', warning_5min: '08:55' },
      recent_adherence: [
        { event_date: '2026-11-29', taken: true, simulated: false },
        { event_date: '2026-11-30', taken: false },          // no flag (provenance could not be read): no label
      ] },
  ],
};

function rowOf(table: HTMLElement, name: string) {
  return within(table).getByRole('rowheader', { name: new RegExp(name, 'i') }).closest('tr') as HTMLElement;
}

describe('Reminders tab', () => {
  it('labels the simulated dose reports behind "Taken" and "Missed on", and only those', async () => {
    const view = render(<RemindersSection lazy={{ status: 'ok', data: reminders }} onRetry={() => undefined} />);
    expect(screen.getByTestId('simulated-reminder-doses').textContent)
      .toMatch(/Simulated\s*2 of 5 dose reports in the last 7 days are simulated/);
    const table = screen.getByRole('table', { name: /Reminder schedule/ });
    const [, , , , taken, missed] = Array.from(rowOf(table, 'metformin').children) as HTMLElement[];
    expect(taken.textContent).toBe('33% (1 of 3) Simulated');
    // Nov 29 was simulated, Nov 30 was not
    expect(missed.textContent).toBe('Nov 29 Simulated, Nov 30');
    const other = Array.from(rowOf(table, 'lisinopril').children) as HTMLElement[];
    expect(within(other[4]).queryByText('Simulated')).toBeNull();
    expect(within(other[5]).queryByText('Simulated')).toBeNull();
    expect(view.container.querySelectorAll('[data-simulated]').length).toBe(3);
    await expectNoAxeViolations(view.container);
  });

  it('shows no label when no dose report is simulated', () => {
    const plain = { medications: [{ ...reminders.medications[1] }] };
    const view = render(<RemindersSection lazy={{ status: 'ok', data: plain }} onRetry={() => undefined} />);
    expect(screen.queryByTestId('simulated-reminder-doses')).toBeNull();
    expect(view.container.querySelectorAll('[data-simulated]').length).toBe(0);
  });
});
