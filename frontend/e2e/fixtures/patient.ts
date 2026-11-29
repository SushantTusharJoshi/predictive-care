import type { Fixture } from './types';
import { ADHERENCE_SUMMARY, MEDICATIONS, PATIENTS, mrn, pid } from './shared';

// Patient (self scope): their own record from GET /patients/me and their email preferences.
const p = PATIENTS[1];

const RECORD = {
  patient_id: pid(p.n), mrn: mrn(p.n), first_name: p.first_name, last_name: p.last_name, age: p.age,
  email: `patient${p.n}@example.test`, medications: MEDICATIONS, adherence_summary: ADHERENCE_SUMMARY,
  upcoming_visits: [
    { recommendation_id: 'r-10', visit_type: 'telehealth', status: 'modified', window_start: '2026-12-03', window_end: '2026-12-10', visit_date: '2026-12-05' },
    { recommendation_id: 'r-12', visit_type: 'follow_up', status: 'pending', window_start: '2026-12-15', window_end: '2026-12-22', visit_date: null },
    { recommendation_id: null, visit_type: 'annual_physical', status: 'self_reported', visit_date: '2027-01-14' },
  ],
};

export const patient: Fixture = {
  role: 'patient',
  me: {
    username: 'patient2', role: 'patient', name: `${p.first_name} ${p.last_name}`, demo: false,
    permissions: ['view_own_record', 'view_own_visits', 'view_reminders', 'view_adherence', 'record_responses'],
    visibility: { scope: 'self', view: 'self', field_groups: ['adherence', 'basic', 'contact', 'identity', 'medications', 'record_id', 'visits'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/patients/me', body: RECORD },
    { method: 'GET', path: '/notifications/preferences', body: { appointment_emails: true, dose_emails: false } },
  ],
};
