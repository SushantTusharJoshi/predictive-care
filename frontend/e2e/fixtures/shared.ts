// Synthetic records shared by the role fixtures. Every name, MRN and value here is made up for the UI audit.
// Each role fixture copies only the fields its role is shown, following backend/app/services/visibility.py.

export const PATIENTS = [
  { n: 1, first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', race: 'white', bmi: 31.2, insurance_type: 'medicare', adherence_archetype: 'poor', city: 'Columbus', state: 'OH', zip: '43004' },
  { n: 2, first_name: 'Marcus', last_name: 'Cole', age: 58, gender: 'M', race: 'black', bmi: 28.4, insurance_type: 'private', adherence_archetype: 'moderate', city: 'Dayton', state: 'OH', zip: '45402' },
  { n: 3, first_name: 'Lena', last_name: 'Duarte', age: 64, gender: 'F', race: 'hispanic', bmi: 26.9, insurance_type: 'employer', adherence_archetype: 'good', city: 'Akron', state: 'OH', zip: '44301' },
  { n: 4, first_name: 'Samuel', last_name: 'Ekwueme', age: 81, gender: 'M', race: 'black', bmi: 24.1, insurance_type: 'medicare', adherence_archetype: 'erratic', city: 'Toledo', state: 'OH', zip: '43604' },
  { n: 5, first_name: 'Grace', last_name: 'Fischer', age: 47, gender: 'F', race: 'white', bmi: 33.8, insurance_type: 'medicaid', adherence_archetype: 'excellent', city: 'Cleveland', state: 'OH', zip: '44113' },
  { n: 6, first_name: 'Hiro', last_name: 'Gonda', age: 69, gender: 'M', race: 'asian', bmi: 22.7, insurance_type: 'private', adherence_archetype: 'good', city: 'Cincinnati', state: 'OH', zip: '45202' },
  { n: 7, first_name: 'Priya', last_name: 'Hale', age: 55, gender: 'F', race: 'asian', bmi: 29.5, insurance_type: 'uninsured', adherence_archetype: 'moderate', city: 'Columbus', state: 'OH', zip: '43215' },
  { n: 8, first_name: 'Tomas', last_name: 'Iverson', age: 77, gender: 'M', race: 'white', bmi: 30.3, insurance_type: 'medicare', adherence_archetype: 'poor', city: 'Dayton', state: 'OH', zip: '45405' },
];

export const pid = (n: number) => `pt-000${n}`;
export const mrn = (n: number) => `PC-000000${n}`;

export const RISK = [0.82, 0.46, 0.18, 0.74, 0.09, 0.33, 0.58, 0.91];

// the list response the server returns, already reduced to the given fields
export function patientList(rows: Record<string, unknown>[]) {
  return { patients: rows, total: rows.length, page: 1, page_size: 50, total_pages: 1 };
}

export const MEDICATIONS = [
  { medication_id: 'm-1', medication_name: 'metformin', dosage: '500 mg', frequency: 'twice_daily', active: true, reminder_time_1: '08:00', reminder_time_2: '20:00' },
  { medication_id: 'm-2', medication_name: 'lisinopril', dosage: '10 mg', frequency: 'once_daily', active: true, reminder_time_1: '09:00' },
  { medication_id: 'm-3', medication_name: 'atorvastatin', dosage: '20 mg', frequency: 'once_daily', active: true, reminder_time_1: '21:00' },
  { medication_id: 'm-4', medication_name: 'amlodipine', dosage: '5 mg', frequency: 'once_daily', active: false },
];

export const ADHERENCE_SUMMARY = [
  { medication_name: 'metformin', adherence_pct: 62.5, taken_count: 35, total_events: 56, avg_latency_min: 41, first_event: '2026-10-01', last_event: '2026-11-25' },
  { medication_name: 'lisinopril', adherence_pct: 85.7, taken_count: 24, total_events: 28, avg_latency_min: 12, first_event: '2026-10-29', last_event: '2026-11-25' },
  { medication_name: 'atorvastatin', adherence_pct: 92.9, taken_count: 26, total_events: 28, avg_latency_min: 8, first_event: '2026-10-29', last_event: '2026-11-25' },
];

export const STATS = {
  total_patients: 12480,
  avg_age: 61.4,
  er_visits_30d: 318,
  pending_recommendations: 27,
  by_archetype: { excellent: 2104, good: 3870, moderate: 3312, poor: 1981, erratic: 1213 },
  model_metrics: {
    er_visit_30d: { auc: 0.812 },
    care_need_30d: { auc: 0.774 },
    care_need_90d: { auc: 0.731 },
  },
};
