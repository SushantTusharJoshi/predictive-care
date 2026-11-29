import type { Fixture } from './types';
import { PATIENTS, mrn, pid } from './shared';

// Care coordinator (contact_scheduling view, care-team scope): names, contact and visits only.
const visits: Record<number, unknown[]> = {
  1: [{ recommendation_id: 'r-1', visit_type: 'follow_up', status: 'approved', window_start: '2026-12-01', window_end: '2026-12-08', visit_date: null }],
  2: [{ recommendation_id: 'r-10', visit_type: 'telehealth', status: 'modified', window_start: '2026-12-03', window_end: '2026-12-10', visit_date: '2026-12-05' }],
  4: [{ recommendation_id: 'r-2', visit_type: 'telehealth', status: 'pending', window_start: '2026-12-02', window_end: '2026-12-09', visit_date: null }],
  5: [{ recommendation_id: null, visit_type: 'annual_physical', status: 'self_reported', visit_date: '2027-01-14' }],
};

const CARE_TEAM = {
  patients: PATIENTS.slice(0, 6).map(p => ({
    patient_id: pid(p.n), mrn: mrn(p.n), first_name: p.first_name, last_name: p.last_name,
    email: `patient${p.n}@example.test`, address_city: p.city, address_state: p.state, address_zip: p.zip,
    upcoming_visits: visits[p.n] || [],
  })),
};

export const coordinator: Fixture = {
  role: 'coordinator',
  me: {
    username: 'coordinator', role: 'coordinator', name: 'Jordan Reyes', demo: false,
    permissions: ['view_patients', 'search_patients', 'view_contact', 'view_alerts', 'view_scheduling',
      'create_recommendations', 'schedule_visits'],
    visibility: { scope: 'care_team', view: 'contact_scheduling', field_groups: ['basic', 'contact', 'identity', 'record_id', 'visits'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/schedule/care-team', body: CARE_TEAM },
  ],
};
