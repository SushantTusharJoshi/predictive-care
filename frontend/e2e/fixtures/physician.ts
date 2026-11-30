import type { Fixture } from './types';
import { ADHERENCE_SUMMARY, MEDICATIONS, PATIENTS, STATS, mrn, patientList, pid } from './shared';

// Physician (clinical_full view, care-team scope). The list route carries no risk for this role
// (risk_scores is null), as in backend/app/main.py list_patients; risk comes from the detail route.
const rows = PATIENTS.map(p => ({
  patient_id: pid(p.n), mrn: mrn(p.n), first_name: p.first_name, last_name: p.last_name, age: p.age,
  gender: p.gender, race: p.race, bmi: p.bmi, insurance_type: p.insurance_type,
  adherence_archetype: p.adherence_archetype, email: `patient${p.n}@example.test`,
  address_city: p.city, address_state: p.state, address_zip: p.zip, risk_scores: null, risk_calibrated: null,
}));

const feature = (feature: string, shap_value: number) => ({ feature, shap_value });

const detail = {
  ...rows[0],
  sdoh_risk_factors: ['food_insecurity', 'transportation_barrier'],
  diagnoses: [
    { diagnosis_id: 'd-1', condition: 'type_2_diabetes', severity: 'moderate', status: 'active' },
    { diagnosis_id: 'd-2', condition: 'hypertension', severity: 'severe', status: 'active' },
    { diagnosis_id: 'd-3', condition: 'hyperlipidemia', severity: 'mild', status: 'managed' },
  ],
  medications: MEDICATIONS,
  adherence_summary: ADHERENCE_SUMMARY,
  encounters: [
    { encounter_id: 'e-1', encounter_date: '2026-11-12', encounter_type: 'outpatient', chief_complaint: 'follow_up' },
    { encounter_id: 'e-2', encounter_date: '2026-10-03', encounter_type: 'emergency', chief_complaint: 'chest_pain' },
    { encounter_id: 'e-3', encounter_date: '2026-08-21', encounter_type: 'outpatient', chief_complaint: 'medication_review' },
  ],
  predictions: {
    er_visit_30d: { probability: 0.82, risk_level: 'high', calibrated: true, top_features: [feature('missed_doses_30d', 0.21), feature('age', 0.09), feature('er_visits_365d', 0.07)] },
    care_need_30d: { probability: 0.46, risk_level: 'moderate', calibrated: true, top_features: [feature('bmi', 0.05), feature('adherence_rate', -0.04)] },
  },
  recent_adherence: [],
  // synthetic: one entry the patient reported at sign-up (GET /patients/{id} field "allergies", active entries only)
  allergies: [
    { allergy_id: 4, substance: 'Penicillin', reaction: 'Hives', severity: 'moderate', no_known_allergies: false,
      source: 'patient', recorded_by_role: 'patient', recorded_at: '2026-11-20T10:00:00' },
  ],
  // synthetic: stored reference ranges on three rows, none on the last (its range reads "Not supplied")
  labs: [
    { lab_id: 'l-1', test_name: 'hba1c', value: 7.4, unit: '%', reference_low: 4.0, reference_high: 5.6, flag: 'high', lab_date: '2026-11-10' },
    { lab_id: 'l-2', test_name: 'potassium', value: 3.2, unit: 'mmol/L', reference_low: 3.5, reference_high: 5.1, flag: 'low', lab_date: '2026-11-10' },
    { lab_id: 'l-3', test_name: 'creatinine', value: 0.9, unit: 'mg/dL', reference_low: 0.6, reference_high: 1.2, flag: null, lab_date: '2026-11-10' },
    { lab_id: 'l-4', test_name: 'vitamin_d', value: 28, unit: 'ng/mL', reference_low: null, reference_high: null, flag: null, lab_date: '2026-09-02' },
  ],
  vitals: [],
  // synthetic: the claim check after an ER visit for chest pain while lisinopril was reported taken
  claim_reliability: {
    label: 'mixed', not_enough_data: false, mixed: true, reliability: 0.462, interval: [0.211, 0.727],
    interval_width: 0.516, checks: 7, checks_confirmed: 4, checks_contradicted: 3, claim_weight: 0.211,
    claimed_adherence_pct: 91.2, refill_adherence_pct: 74.5, effective_adherence_pct: 78.0, missing: [],
    er_reason: 'ER visit on 2026-10-03 (chest pain) after lisinopril was reported taken.', as_of: '2026-11-20',
  },
};

const QUEUE = {
  clinical: true, can_decide: true, can_schedule: false, flags_visible: true, flagged_count: 1,
  reason_categories: ['clinical_judgment', 'patient_preference', 'already_scheduled', 'data_error'],
  visit_types: ['follow_up', 'telehealth', 'medication_review'],
  items: [
    { recommendation_id: 'r-1', patient_id: pid(1), mrn: mrn(1), patient_name: 'Ava Bennett', prediction_type: 'er_visit_30d',
      predicted_probability: 0.82, risk_band: 'high', threshold: 0.5, visit_type: 'follow_up', window_start: '2026-12-01',
      window_end: '2026-12-08', status: 'pending', created_at: '2026-11-26T14:02:00Z',
      flag: { flag_id: 7, reason: 'Score well above threshold, please review again.', flagged_at: '2026-11-27T09:15:00Z' } },
    { recommendation_id: 'r-2', patient_id: pid(4), mrn: mrn(4), patient_name: 'Samuel Ekwueme', prediction_type: 'care_need_30d',
      predicted_probability: 0.74, risk_band: 'high', threshold: 0.5, visit_type: 'telehealth', window_start: '2026-12-02',
      window_end: '2026-12-09', status: 'pending', created_at: '2026-11-26T15:40:00Z', flag: null },
    { recommendation_id: 'r-3', patient_id: pid(7), mrn: mrn(7), patient_name: 'Priya Hale', prediction_type: 'care_need_90d',
      predicted_probability: 0.58, risk_band: 'medium', threshold: 0.5, visit_type: 'medication_review', window_start: '2026-12-10',
      window_end: '2026-12-24', status: 'pending', created_at: '2026-11-27T11:05:00Z', flag: null },
  ],
};

// L-9: an invited nurse waiting for this physician to confirm two copied care-team patients
const TEAM_REQUESTS = {
  can_decide: true,
  requests: [
    { invite_id: '0b9c1f8e-5a51-4c55-9d4e-3f6a1f0e2c11', staff: 'new.nurse@example.test', role: 'nurse',
      same_team_as: 'rn.williams', invited_by: 'it.admin', created_at: '2026-11-28T16:00:00Z',
      mrns: [mrn(1), mrn(4)], patient_count: 2 },
  ],
};

export const physician: Fixture = {
  role: 'physician',
  me: {
    username: 'dr.patel', role: 'physician', name: 'Dr. Anika Patel', demo: false,
    permissions: ['view_patients', 'search_patients', 'view_clinical', 'view_predictions', 'view_alerts',
      'approve_recommendations', 'view_shap', 'view_trust_scores', 'view_longitudinal', 'view_adherence',
      'view_reminders', 'view_scheduling', 'view_hitl', 'view_ml_metrics', 'override_predictions',
      'create_patients', 'record_responses', 'create_recommendations', 'classify_prescriptions', 'confirm_care_team',
      'record_encounters', 'record_allergies', 'correct_allergies'],
    visibility: { scope: 'care_team', view: 'clinical_full', field_groups: ['*'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/stats', body: STATS },
    { method: 'GET', path: '/patients', body: patientList(rows) },
    { method: 'GET', path: '/patients/:id', body: detail },
    { method: 'GET', path: '/approvals/queue', body: QUEUE },
    { method: 'GET', path: '/staff/care-team-requests', body: TEAM_REQUESTS },
  ],
};
