import type { Fixture } from './types';
import { PATIENTS, mrn, patientList, pid } from './shared';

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

export const pharmacist: Fixture = {
  role: 'pharmacist',
  me: {
    username: 'ph.chen', role: 'pharmacist', name: 'Wei Chen', demo: false,
    permissions: ['view_patients', 'search_patients', 'view_medications', 'view_adherence', 'view_reminders',
      'view_refills', 'view_inventory', 'flag_refills', 'classify_prescriptions'],
    visibility: { scope: 'all', view: 'medication', field_groups: ['adherence', 'archetype', 'basic', 'identity', 'medications', 'record_id', 'refills'], deidentified: false },
  },
  routes: [
    { method: 'GET', path: '/pharmacy/inventory', body: INVENTORY },
    { method: 'GET', path: '/patients', body: patientList(rows) },
  ],
};
