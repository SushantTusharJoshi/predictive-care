import type { Fixture } from './types';
import { PATIENTS, RISK, STATS, mrn, patientList } from './shared';

// Admin (de-identified view, all patients): MRN only, no names or patient ids, list risk included.
const rows = PATIENTS.map((p, i) => ({
  mrn: mrn(p.n), age: p.age, gender: p.gender, bmi: p.bmi, adherence_archetype: p.adherence_archetype,
  risk_scores: { er_visit_30d: RISK[i], care_need_30d: Number((RISK[i] * 0.7).toFixed(2)) },
  risk_calibrated: { er_visit_30d: true, care_need_30d: false },
}));

const group = (g: string, n: number, positives: number, recall: number | null, enough: boolean) => ({
  group: g, n, positives, observed_rate: positives / n, mean_predicted: positives / n + 0.01,
  flagged_rate: 0.18, recall, false_positive_rate: 0.07, roc_auc: enough ? 0.79 : null, enough_data: enough,
});

const METRICS = {
  er_visit_30d: {
    auc: 0.8121, f1: 0.5634, precision: 0.5012, recall: 0.6433,
    feature_importances: [
      { feature: 'missed_doses_30d', importance: 0.1832 }, { feature: 'er_visits_365d', importance: 0.1417 },
      { feature: 'age', importance: 0.0921 }, { feature: 'bmi', importance: 0.0644 },
      { feature: 'n_sdoh_risks', importance: 0.0518 },
    ],
    fairness: {
      threshold: 0.5, min_positives_for_rates: 10,
      groups: [group('excellent', 420, 21, 0.62, true), group('good', 770, 46, 0.65, true),
        group('moderate', 660, 59, 0.66, true), group('poor', 396, 52, 0.69, true), group('erratic', 61, 6, null, false)],
    },
  },
  care_need_30d: { auc: 0.7744, f1: 0.4811, precision: 0.4502, recall: 0.5166 },
};

const AUDIT = {
  events: [
    { timestamp: '2026-11-28T09:12:44Z', user: 'dr.patel', role: 'physician', action: 'view_patient', resource: `patient/${mrn(1)}`, details: { outcome: 'allowed' } },
    { timestamp: '2026-11-28T09:10:02Z', user: 'admin', role: 'admin', action: 'flag_decision', resource: 'recommendation/r-9', details: { outcome: 'allowed' } },
    { timestamp: '2026-11-28T08:58:31Z', user: 'ph.chen', role: 'pharmacist', action: 'list_patients', resource: 'page=1', details: null },
  ],
};

const OVERSIGHT = {
  overdue_days: 3, can_flag: true,
  against_model: [
    { recommendation_id: 'r-9', mrn: mrn(8), prediction_type: 'er_visit_30d', predicted_probability: 0.91, threshold: 0.5,
      visit_type: 'follow_up', status: 'rejected', decided_by: 'rn.williams', decided_at: '2026-11-25T16:20:00Z',
      reason_category: 'patient_preference', flagged_for_review: true },
    { recommendation_id: 'r-10', mrn: mrn(2), prediction_type: 'care_need_30d', predicted_probability: 0.64, threshold: 0.5,
      visit_type: 'telehealth', status: 'modified', decided_by: 'dr.patel', decided_at: '2026-11-26T10:05:00Z',
      reason_category: 'clinical_judgment', flagged_for_review: false },
  ],
  overdue: [
    { recommendation_id: 'r-11', mrn: mrn(4), prediction_type: 'er_visit_30d', predicted_probability: 0.74, threshold: 0.5,
      visit_type: 'follow_up', status: 'pending', days_pending: 5, flagged_for_review: false },
  ],
  flags: [
    { flag_id: 7, recommendation_id: 'r-9', mrn: mrn(8), prediction_type: 'er_visit_30d', recommendation_status: 'rejected',
      flagged_by: 'admin', reason: 'Score well above threshold, please review again.', created_at: '2026-11-27T09:15:00Z' },
  ],
};

const INVITES = {
  invites: [
    { id: 'inv-1', email_masked: 'j***@example.test', role: 'nurse', status: 'pending', care_team_mrns: [mrn(1), mrn(2)],
      same_team_as: null, invited_by: 'admin', created_at: '2026-11-27T12:00:00Z', expires_at: '2026-12-04T12:00:00Z' },
    { id: 'inv-2', email_masked: 'm***@example.test', role: 'physician', status: 'accepted', care_team_mrns: [],
      same_team_as: 'dr.patel', invited_by: 'admin', created_at: '2026-11-20T08:30:00Z', expires_at: '2026-11-27T08:30:00Z',
      team_confirmation: { pending: 3, confirmed: 2, declined: 0 } },
  ],
  can_send: true,
};

// GET /oversight/reliance (research seed, backend/app/services/reliance.py): aggregates only, no patient rows. One
// group under the server's minimum of 10 decisions, so the "too few decisions" state is audited too.
const RELIANCE = {
  total_decisions: 46, outcome_unknown: 6, data_latest: '2026-11-27',
  rules: {
    override: 'a rejected or modified recommendation, or an overridden score; an approval follows the model',
    group: 'rationale_viewed sent true, sent false, or not sent (not recorded)',
    right: 'recommendation decisions only: the model said yes at or above the live threshold and the outcome matched',
    min_decisions: 10,
  },
  groups: {
    viewed: { decisions: 24, overrides: 6, override_rate: 0.25, timed_decisions: 22, median_seconds: 38.4 },
    not_viewed: { decisions: 15, overrides: 2, override_rate: 0.133, timed_decisions: 14, median_seconds: 12.9 },
    not_recorded: { decisions: 7, overrides: 2, override_rate: null, timed_decisions: 0, median_seconds: null },
  },
  by_model_correctness: {
    model_right: { decisions: 21, followed: 17, follow_rate: 0.81 },
    model_wrong: { decisions: 13, followed: 6, follow_rate: 0.462 },
  },
};

// GET /admin/demo-leads as the demo admin gets it: every address masked
const DEMO_LEADS = {
  leads: [
    { email_masked: 'v***@example.test', created_at: '2026-11-30T09:15:00+00:00', consent: true },
    { email_masked: 'r***@example.test', created_at: '2026-11-29T16:40:00+00:00', consent: true },
  ],
  total: 2, page: 1, page_size: 50, masked: true, retention_days: 90,
};

export const admin: Fixture = {
  role: 'admin',
  me: {
    username: 'admin', role: 'admin', name: 'Site Admin', demo: false,
    permissions: ['view_patients', 'view_deidentified', 'view_predictions', 'view_admin', 'view_alerts',
      'manage_users', 'view_ml_metrics', 'view_audit', 'view_hitl', 'view_scheduling', 'view_oversight',
      'flag_decisions', 'invite_staff'],
    visibility: { scope: 'all', view: 'deidentified', field_groups: ['archetype', 'basic', 'predictions', 'record_id', 'social'], deidentified: true },
  },
  routes: [
    { method: 'GET', path: '/stats', body: STATS },
    { method: 'GET', path: '/patients', body: patientList(rows) },
    { method: 'GET', path: '/audit', body: AUDIT },
    { method: 'GET', path: '/models/metrics', body: METRICS },
    { method: 'GET', path: '/oversight', body: OVERSIGHT },
    { method: 'GET', path: '/oversight/reliance', body: RELIANCE },
    { method: 'GET', path: '/staff/invites', body: INVITES },
    { method: 'GET', path: '/admin/demo-leads', body: DEMO_LEADS },
  ],
};
