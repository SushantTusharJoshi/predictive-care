import type { Fixture } from './types';
import { ADHERENCE_SUMMARY, MEDICATIONS, PATIENTS, mrn, patientList, pid } from './shared';

// Pharmacist (medication view, all patients): identity, basic and archetype fields, no clinical data.
const rows = PATIENTS.map(p => ({
  patient_id: pid(p.n), mrn: mrn(p.n), first_name: p.first_name, last_name: p.last_name, age: p.age,
  gender: p.gender, adherence_archetype: p.adherence_archetype, risk_scores: null, risk_calibrated: null,
}));

const INVENTORY = {
  medications: [
    { medication_name: 'metformin', active_patients: 2140, refills_90d: 5980, late_refills_90d: 612, avg_supply_days: 30 },
    { medication_name: 'lisinopril', active_patients: 1876, refills_90d: 5203, late_refills_90d: 441, avg_supply_days: 30 },
    { medication_name: 'atorvastatin', active_patients: 1652, refills_90d: 3310, late_refills_90d: 287, avg_supply_days: 60 },
    { medication_name: 'insulin_glargine', active_patients: 498, refills_90d: 1402, late_refills_90d: 233, avg_supply_days: null },
  ],
};

// Prescription photos patients sent, waiting for a decision: one read cleanly, one the reader flagged
const UPLOADS = {
  uploads: [PATIENTS[0], PATIENTS[1]].map((p, i) => ({
    id: 40 + i, patient_id: pid(p.n), mrn: mrn(p.n), patient_name: `${p.first_name} ${p.last_name}`,
    fields: i === 0
      ? { drug_name: 'atorvastatin', strength: '20 mg', dose: '1 tablet', frequency: 'once_daily' }
      : { drug_name: 'metformin', strength: '1000 mg', dose: '3 tablets', frequency: 'twice_daily' },
    label: i === 0 ? 'valid' : 'unsafe_dose', needs_review: i !== 0, flagged: i !== 0,
    created_at: `2026-11-2${8 + i}T09:00:00`,
  })),
};

// GET /patients/{id}/interaction-check for the active medicines above. Fixture text, not real label text.
const DAILYMED = 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=';
const label = (drug: string, set: string) => ({ label_of: drug, status: 'not_found', set_id: set,
  effective_time: '2026-11-16', dailymed_url: `${DAILYMED}${set}` });
const INTERACTIONS = {
  status: 'checked', medicines: ['atorvastatin', 'lisinopril', 'metformin'],
  labels: [{ drug: 'atorvastatin', found: true }, { drug: 'lisinopril', found: true }, { drug: 'metformin', found: true }],
  pairs: [
    { drug_a: 'atorvastatin', drug_b: 'lisinopril', found: false,
      checks: [label('atorvastatin', 'set-ator'), label('lisinopril', 'set-lis')] },
    { drug_a: 'atorvastatin', drug_b: 'metformin', found: true,
      label_wording: { level: 'Mentioned', trigger: null, from_label: 'metformin', span: null },
      checks: [label('atorvastatin', 'set-ator'),
      { ...label('metformin', 'set-met'), status: 'found', match: 'name', term: 'atorvastatin', excerpt_kind: 'table',
        excerpt: 'Mentioned in a data table in the label; open the label to read it' }] },
    { drug_a: 'lisinopril', drug_b: 'metformin', found: true,
      label_wording: { level: 'Monitor', trigger: 'monitor', from_label: 'metformin', span: [90, 97] },
      checks: [
        label('lisinopril', 'set-lis'),
        { ...label('metformin', 'set-met'), status: 'found', match: 'class', term: 'ACE inhibitors', excerpt_kind: 'prose',
          excerpt: 'Fixture sentence: an ACE inhibitor given with metformin may change blood glucose control; monitor blood glucose.' }] },
  ],
  source: 'openFDA drug label API (api.fda.gov/drug/label.json)',
  note: 'From FDA drug label text via openFDA. Not graded by severity and not a safety clearance; a pharmacist confirms.',
};

export const pharmacist: Fixture = {
  role: 'pharmacist',
  me: {
    username: 'ph.chen', role: 'pharmacist', name: 'Wei Chen', demo: false,
    permissions: ['view_patients', 'search_patients', 'view_medications', 'view_adherence', 'view_reminders',
      'view_refills', 'view_inventory', 'flag_refills', 'classify_prescriptions', 'review_patient_prescriptions',
      'record_refills', 'record_allergies', 'correct_allergies', 'check_interactions'],
    visibility: { scope: 'all', view: 'medication', field_groups: ['adherence', 'allergies', 'archetype', 'basic', 'identity', 'medications', 'record_id', 'refills'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/pharmacy/inventory', body: INVENTORY },
    { method: 'GET', path: '/prescriptions/patient-uploads', body: UPLOADS },
    { method: 'GET', path: '/patients', body: patientList(rows) },
    { method: 'GET', path: '/patients/:id/interaction-check', body: INTERACTIONS },
    // one patient in the medication view (backend/app/services/visibility.py): no clinical fields
    { method: 'GET', path: '/patients/:id', body: {
      ...rows[0], medications: MEDICATIONS, adherence_summary: ADHERENCE_SUMMARY, recent_adherence: [],
      refills: [
        { medication_name: 'metformin', refill_date: '2026-10-20', supply_days: 30, expected_gap_days: 30, actual_gap_days: 34 },
        { medication_name: 'lisinopril', refill_date: '2026-11-10', supply_days: 30, expected_gap_days: 30, actual_gap_days: 30 },
      ],
      visibility: 'medication',
    } },
  ],
};
