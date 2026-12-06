import type { Fixture } from './types';
import { ADHERENCE_SUMMARY, MEDICATIONS, PATIENTS, mrn, pid } from './shared';

// Patient (self scope): their own record from GET /patients/me and their email preferences.
const p = PATIENTS[1];

const RECORD = {
  patient_id: pid(p.n), mrn: mrn(p.n), first_name: p.first_name, last_name: p.last_name, age: p.age,
  email: `patient${p.n}@example.test`, medications: MEDICATIONS, adherence_summary: ADHERENCE_SUMMARY,
  allergies: [],   // nothing recorded yet: the card reads "Not recorded"
  upcoming_visits: [
    { recommendation_id: 'r-10', visit_type: 'telehealth', status: 'modified', window_start: '2026-12-03', window_end: '2026-12-10', visit_date: '2026-12-05' },
    { recommendation_id: 'r-12', visit_type: 'follow_up', status: 'pending', window_start: '2026-12-15', window_end: '2026-12-22', visit_date: null },
    { recommendation_id: null, visit_type: 'annual_physical', status: 'self_reported', visit_date: '2027-01-14' },
  ],
};

// Prescription photos this patient sent: one waiting, one confirmed (with its reminder times), one not accepted
const UPLOADS = {
  uploads: [
    { id: 3, fields: { drug_name: 'atorvastatin', strength: '20 mg', dose: '1 tablet', frequency: 'once_daily' }, status: 'pending',
      status_text: 'waiting for your pharmacist', reject_reason: null, reminder_times: [], created_at: '2026-11-29T09:12:00', decided_at: null },
    { id: 2, fields: { drug_name: 'lisinopril', strength: '10 mg', dose: '1 tablet', frequency: 'twice_daily' }, status: 'confirmed',
      status_text: 'confirmed', reject_reason: null, reminder_times: ['08:00', '20:00'], created_at: '2026-11-27T17:40:00', decided_at: '2026-11-28T10:05:00' },
    { id: 1, fields: { drug_name: 'warfarin', strength: null, dose: null, frequency: null }, status: 'rejected', status_text: 'not accepted',
      reject_reason: 'The photo is blurred. Please send a new photo in good light.', reminder_times: [], created_at: '2026-11-20T08:00:00', decided_at: '2026-11-20T11:30:00' },
  ],
};

// GET /patients/me/caregivers (FR-3.3.5): one caregiver who can see the reminders, one invitation still open, so the
// "Remove access" buttons and the invite form are both audited, and one link the caregiver ended itself
const CAREGIVERS = {
  caregivers: [
    { id: 'cl-1', email: 'family.member@example.test', status: 'active', created_at: '2026-12-01T10:00:00+00:00',
      expires_at: '2026-12-04T10:00:00+00:00', accepted_at: '2026-12-01T11:00:00+00:00', revoked_at: null, revoked_by: null },
    { id: 'cl-2', email: 'neighbour@example.test', status: 'pending', created_at: '2026-12-03T09:00:00+00:00',
      expires_at: '2026-12-06T09:00:00+00:00', accepted_at: null, revoked_at: null, revoked_by: null },
    { id: 'cl-3', email: 'cousin@example.test', status: 'revoked', created_at: '2026-11-20T10:00:00+00:00',
      expires_at: '2026-11-23T10:00:00+00:00', accepted_at: '2026-11-20T12:00:00+00:00',
      revoked_at: '2026-12-02T18:30:00+00:00', revoked_by: 'caregiver' },
  ],
  can_manage: true,
};

export const patient: Fixture = {
  role: 'patient',
  me: {
    username: 'patient2', role: 'patient', name: `${p.first_name} ${p.last_name}`, demo: false,
    permissions: ['view_own_record', 'view_own_visits', 'view_reminders', 'view_adherence', 'record_responses',
      'submit_prescriptions', 'record_allergies'],
    visibility: { scope: 'self', view: 'self', field_groups: ['adherence', 'allergies', 'basic', 'contact', 'identity', 'medications', 'record_id', 'visits'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/patients/me', body: RECORD },
    { method: 'GET', path: '/patients/me/prescriptions', body: UPLOADS },
    { method: 'GET', path: '/notifications/preferences', body: { appointment_emails: true, dose_emails: false } },
    { method: 'GET', path: '/patients/me/caregivers', body: CAREGIVERS },
  ],
};
