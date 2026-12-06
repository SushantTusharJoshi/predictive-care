// What each audited role may not see or do, for the RBAC checks (C2, C3, C5, C6, C17 in docs/ui/rules.md).
// Built from the role fixtures (GET /auth/me permissions and visibility) so it follows the backend, not the UI.
import { FIXTURES } from './fixtures';
import { PATIENTS } from './fixtures/shared';

// A copy of FIELD_GROUPS in backend/app/services/visibility.py: which response keys belong to which field group.
export const FIELD_GROUPS: Record<string, string[]> = {
  record_id: ['mrn'],
  identity: ['first_name', 'last_name', 'date_of_birth', 'name', 'patient_name'],
  contact: ['address_city', 'address_state', 'address_zip', 'phone', 'email'],
  basic: ['age', 'gender', 'insurance_type'],
  social: ['race', 'ethnicity', 'bmi', 'smoker', 'n_sdoh_risks', 'sdoh_risk_factors'],
  archetype: ['adherence_archetype'],
  diagnoses: ['diagnoses'],
  medications: ['medications'],
  adherence: ['adherence_summary', 'recent_adherence'],
  refills: ['refills'],
  labs: ['labs'],
  vitals: ['vitals'],
  encounters: ['encounters'],
  notes: ['notes', 'chief_complaint'],
  predictions: ['predictions', 'risk_scores', 'risk_calibrated'],
  model: ['trust_scores'],
  visits: ['upcoming_visits'],
};

// Keys a role's own routes send by design outside its field groups. The caregiver has no field groups
// (visibility.py); its two reads (backend/app/routers/caregivers.py, FR-3.3.5) send the inviting patient's first name
// and approved upcoming visits, and nothing else from the record.
const OWN_ROUTE_KEYS: Record<string, string[]> = { caregiver: ['first_name', 'upcoming_visits'] };

// Response keys the role's view leaves out. Physicians see every group ('*'); signed-out pages see none.
export function forbiddenKeys(role: string): string[] {
  const me = FIXTURES[role]?.me;
  const all = Object.values(FIELD_GROUPS).flat();
  if (!me) return all;
  const groups = me.visibility.field_groups;
  if (groups.includes('*')) return [];
  const allowed = new Set([...groups.flatMap(g => FIELD_GROUPS[g] || []), ...(OWN_ROUTE_KEYS[role] || [])]);
  return all.filter(k => !allowed.has(k));
}

// Seeded strings the role must never be shown: names without the identity group, emails without contact,
// and for a patient every other patient. Last names are matched as whole words, case-sensitive.
export type Seeded = { names: string[]; emails: string[] };
export function forbiddenSeeded(role: string): Seeded {
  const me = FIXTURES[role]?.me;
  const groups = me ? me.visibility.field_groups : [];
  const full = groups.includes('*');
  const self = me?.visibility.scope === 'self' ? me.name : null;
  const others = PATIENTS.filter(p => `${p.first_name} ${p.last_name}` !== self);
  return {
    names: full || (groups.includes('identity') && !self) ? [] : others.map(p => p.last_name),
    emails: full || (groups.includes('contact') && !self) ? [] : others.map(p => `patient${p.n}@example.test`),
  };
}

// Every seeded name and email, for C17 (never in a URL or a page title, whatever the role).
export const ALL_SEEDED: Seeded = {
  names: PATIENTS.flatMap(p => [p.first_name, p.last_name]),
  emails: PATIENTS.map(p => `patient${p.n}@example.test`),
};

// Action controls and the permission each needs (ROLE_PERMISSIONS in backend/app/services/auth.py). A role
// without the permission must have no such button or link at all, enabled or disabled (C3). Nobody holds
// `prescribe` or `sign_orders`, so those controls must not exist for any role.
export const ACTIONS: { label: string; pattern: string; needs: string }[] = [
  { label: 'Approve, reject or modify a recommendation', pattern: '^(approve|reject|modify)\\b', needs: 'approve_recommendations' },
  { label: 'Flag for physician review', pattern: '^flag for (physician )?review', needs: 'flag_decisions' },
  { label: 'Invite staff', pattern: '^invite( staff)?\\b', needs: 'invite_staff' },
  { label: 'Add a patient', pattern: '^(add|new|create) patient', needs: 'create_patients' },
  { label: 'Schedule a visit', pattern: '^schedule( a)?( visit)?$', needs: 'schedule_visits' },
  { label: 'Prescribe', pattern: '\\bprescribe\\b', needs: 'prescribe' },
  { label: 'Sign or discontinue an order', pattern: '^(sign order|e-?sign|discontinue)\\b', needs: 'sign_orders' },
];

export function forbiddenActions(role: string) {
  const perms = new Set(FIXTURES[role]?.me?.permissions || []);
  return ACTIONS.filter(a => !perms.has(a.needs));
}

// Routes each role may not use (C6), taken from the page guards and the nav permissions in lib/roles.ts.
// Routes whose access is not settled in code (for example /dashboard for staff) are left out.
const ADMIN_ONLY = ['/admin', '/admin/invites', '/oversight', '/portal/admin'];
const STAFF_ROUTES = [...ADMIN_ONLY, '/approvals', '/prescriptions', '/portal/care-team', '/portal/pharmacy',
  '/portal/coordinator', '/portal/patient', '/dashboard/patients', '/alerts', '/patient/pt-0001', '/dashboard', '/notifications'];

export const FORBIDDEN_ROUTES: Record<string, string[]> = {
  anonymous: [...STAFF_ROUTES, '/portal/caregiver'],
  physician: [...ADMIN_ONLY, '/portal/pharmacy', '/portal/coordinator', '/portal/patient', '/notifications',
    '/portal/caregiver'],
  pharmacist: [...ADMIN_ONLY, '/approvals', '/portal/care-team', '/portal/coordinator', '/portal/patient',
    '/dashboard/patients', '/alerts', '/notifications', '/portal/caregiver'],
  coordinator: [...ADMIN_ONLY, '/prescriptions', '/portal/care-team', '/portal/pharmacy', '/portal/patient',
    '/dashboard/patients', '/alerts', '/notifications', '/portal/caregiver'],
  patient: [...ADMIN_ONLY, '/approvals', '/prescriptions', '/portal/care-team', '/portal/pharmacy',
    '/portal/coordinator', '/dashboard/patients', '/alerts', '/patient/pt-0001', '/dashboard', '/portal/caregiver'],
  // The admin opens /dashboard/patients and /patient/[id] de-identified (MRN, "Hidden" names) for oversight
  // (owner decision, 2026-11-29); the server allows both and redacts.
  admin: ['/approvals', '/prescriptions', '/portal/care-team', '/portal/pharmacy', '/portal/coordinator',
    '/portal/patient', '/alerts', '/notifications', '/portal/caregiver'],
  // FR-3.3.5: a caregiver uses only its own page; every staff and patient route is closed to it
  caregiver: STAFF_ROUTES,
};

// JSON keys (with a non-empty value) and seeded strings found in a response body. /auth/me is the signed-in
// account, not a patient record, so its `name` is not a leak.
export function leaksInJson(body: unknown, keys: string[], seeded: Seeded): string[] {
  const found = new Set<string>();
  const walk = (v: unknown) => {
    if (Array.isArray(v)) return v.forEach(walk);
    if (v && typeof v === 'object') {
      for (const [k, val] of Object.entries(v)) {
        const empty = val === null || val === undefined || val === '' || (Array.isArray(val) && !val.length);
        if (keys.includes(k) && !empty) found.add(`key ${k}`);
        walk(val);
      }
    } else if (typeof v === 'string') {
      for (const s of seededIn(v, seeded)) found.add(s);
    }
  };
  walk(body);
  return [...found];
}

export function seededIn(text: string, seeded: Seeded, caseless = false): string[] {
  const flags = caseless ? 'i' : '';
  return [
    ...seeded.names.filter(n => new RegExp(`\\b${n}\\b`, flags).test(text)).map(n => `name ${n}`),
    ...seeded.emails.filter(e => text.toLowerCase().includes(e)).map(e => `email ${e}`),
  ];
}
