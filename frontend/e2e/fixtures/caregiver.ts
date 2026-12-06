import type { Fixture } from './types';
import { PATIENTS, pid } from './shared';

// Family caregiver (FR-3.3.5): no patient scope and no field groups (visibility.py gives the role nothing), so it
// reads only its two caregiver routes: the people who invited it (first name only) and one person's caregiver
// summary (upcoming reminders, dose rates, approved visits). A real caregiver account (can_end), so the "Stop seeing"
// card and its confirmation are audited too.
const p = PATIENTS[1];

const CAREGIVING = {
  patients: [{ link_id: 'cl-1', patient_id: pid(p.n), first_name: p.first_name }],
  can_end: true,
};

const SUMMARY = {
  patient_id: pid(p.n),
  reminders: [
    { medication_name: 'metformin', time: '08:00' },
    { medication_name: 'lisinopril', time: '09:00' },
    { medication_name: 'metformin', time: '20:00' },
    { medication_name: 'atorvastatin', time: '21:00' },
  ],
  adherence: {
    as_of: '2026-11-25', rate_7d: 71.4, rate_30d: 80.0, rate_90d: 78.6,
    by_medication: [
      { medication_name: 'atorvastatin', rate_30d: 92.9 },
      { medication_name: 'lisinopril', rate_30d: 85.7 },
      { medication_name: 'metformin', rate_30d: 62.5 },
    ],
  },
  upcoming_visits: [
    { visit_type: 'telehealth', window_start: '2026-12-03', window_end: '2026-12-10', visit_date: '2026-12-05', status: 'modified' },
    { visit_type: 'annual_physical', window_start: null, window_end: null, visit_date: '2027-01-14', status: 'self_reported' },
  ],
};

export const caregiver: Fixture = {
  role: 'caregiver',
  me: {
    username: 'family.member@example.test', role: 'caregiver', name: 'Caregiver', demo: false,
    permissions: ['view_caregiver_summary'],
    visibility: { scope: 'self', view: 'none', field_groups: [], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/patients/me/caregiving', body: CAREGIVING },
    { method: 'GET', path: '/patients/:id/caregiver-summary', body: SUMMARY },
  ],
};
