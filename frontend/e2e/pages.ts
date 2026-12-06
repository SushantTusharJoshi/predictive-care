// The 25 app routes, each opened as the role that sees it, plus the states opened by a click. `expect` is where the page must end up
// (a redirect elsewhere means the auth state or a fixture is wrong, and the check fails).
// `session` seeds sessionStorage before load (sign-up step 3 needs the verified token from step 2).
// `steps` are clicks made after load and before anything is measured, so a tab or a dialog that only opens on
// a click is audited too; such an entry gets a "#state" suffix on its path to keep its own row and screenshots.
export type AuditPage = {
  path: string;
  role: string;
  expect?: string;
  session?: Record<string, string>;
  note?: string;
  // settleMs: how long to wait after the click (default 500), for a click that starts more than one API call
  steps?: { role: 'tab' | 'button'; name: string; settleMs?: number }[];
};

const TOKEN = 'e2e-synthetic-token';

export const PAGES: AuditPage[] = [
  { path: '/', role: 'anonymous' },
  { path: '/#demo-error', role: 'anonymous', expect: '/', note: 'Demo account pressed without an email or consent',
    steps: [{ role: 'button', name: 'physician' }] },
  { path: '/admin', role: 'admin' },
  { path: '/admin#demo-leads', role: 'admin', expect: '/admin', note: 'Demo sign-ins tab open',
    steps: [{ role: 'tab', name: 'Demo sign-ins' }] },
  { path: '/admin/invites', role: 'admin' },
  { path: '/alerts', role: 'physician', note: 'empty: the list route gives physicians no risk' },
  { path: '/approvals', role: 'physician' },
  { path: '/dashboard', role: 'physician' },
  { path: '/dashboard/patients', role: 'physician' },
  { path: `/invite/accept?token=${TOKEN}`, role: 'anonymous' },
  { path: '/notifications', role: 'patient' },
  { path: `/notifications/unsubscribe?token=${TOKEN}`, role: 'anonymous' },
  { path: '/oversight', role: 'admin' },
  { path: '/patient/pt-0001', role: 'physician' },
  { path: '/patient/pt-0001#predictions', role: 'physician', expect: '/patient/pt-0001',
    note: 'Risk predictions tab open: a rating and an override card per target', steps: [{ role: 'tab', name: 'Risk predictions' }] },
  { path: '/patient/pt-0001#adherence', role: 'physician', expect: '/patient/pt-0001', note: 'Adherence tab open',
    steps: [{ role: 'tab', name: 'Adherence' }] },
  { path: '/patient/pt-0001#record-visit', role: 'physician', expect: '/patient/pt-0001', note: 'Record a visit dialog open',
    steps: [{ role: 'button', name: 'Record a visit' }] },
  { path: '/patient/pt-0001#labs', role: 'physician', expect: '/patient/pt-0001', note: 'Labs tab open, with ranges',
    steps: [{ role: 'tab', name: 'Labs and vitals' }] },
  { path: '/patient/pt-0001#record-allergy', role: 'physician', expect: '/patient/pt-0001', note: 'Record an allergy dialog open',
    steps: [{ role: 'button', name: 'Record an allergy' }] },
  { path: '/portal', role: 'physician', expect: '/portal/care-team', note: 'redirects to the role home' },
  { path: '/portal/admin', role: 'admin' },
  { path: '/portal/care-team', role: 'physician' },
  { path: '/portal/caregiver', role: 'caregiver' },
  { path: '/portal/caregiver#stop-seeing', role: 'caregiver', expect: '/portal/caregiver',
    note: 'Stop seeing the reminders: confirmation open', steps: [{ role: 'button', name: 'Stop seeing Marcus’s reminders' }] },
  { path: '/portal/coordinator', role: 'coordinator' },
  { path: '/portal/patient', role: 'patient' },
  { path: '/portal/patient#add-allergy', role: 'patient', expect: '/portal/patient', note: 'Add an allergy dialog open',
    steps: [{ role: 'button', name: 'Add an allergy' }] },
  { path: '/portal/pharmacy', role: 'pharmacist' },
  { path: '/portal/pharmacy#record-refill', role: 'pharmacist', expect: '/portal/pharmacy',
    note: 'Record a refill dialog open', steps: [{ role: 'button', name: 'View refills for Ava Bennett' },
      { role: 'button', name: 'Record a refill of Metformin' }] },
  { path: '/portal/pharmacy#interaction-check', role: 'pharmacist', expect: '/portal/pharmacy',
    note: 'Patient chosen: medicines and the FDA label interaction check',
    steps: [{ role: 'button', name: 'View refills for Ava Bennett', settleMs: 1500 }] },
  { path: '/prescriptions', role: 'pharmacist' },
  { path: '/reset-password', role: 'anonymous' },
  { path: `/reset-password/confirm?token=${TOKEN}`, role: 'anonymous' },
  { path: '/signup', role: 'anonymous' },
  { path: '/signup/complete', role: 'anonymous', session: { signup_token: TOKEN } },
  { path: `/signup/verify?token=${TOKEN}`, role: 'anonymous' },
];

export const VIEWPORTS = [
  { width: 375, height: 812 },
  { width: 768, height: 1024 },
  { width: 1280, height: 800 },
];

// file-name slug for a route: "/" -> "root", "/patient/pt-0001" -> "patient-pt-0001"; the query is dropped
export function slug(path: string): string {
  const p = path.split('?')[0].replace(/^\/|\/$/g, '');
  return p ? p.replace(/[^a-zA-Z0-9]+/g, '-') : 'root';
}
