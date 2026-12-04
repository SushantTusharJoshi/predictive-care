// PC-R1 portal: where each role lands and which nav items it gets. Built from GET /auth/me (role and
// effective permissions). This only shapes the screens; every route is enforced server side
// (backend/app/services/visibility.py), so a hidden link is a convenience, not a control.

export type Me = {
  username: string;
  role: string;
  name: string;
  demo: boolean;
  permissions: string[];
  visibility?: { scope: string; view: string; field_groups: string[]; deidentified: boolean };
};

export type NavItem = { href: string; label: string };

export const ROLE_HOME: Record<string, string> = {
  patient: '/portal/patient',
  nurse: '/portal/care-team',
  physician: '/portal/care-team',
  pharmacist: '/portal/pharmacy',
  coordinator: '/portal/coordinator',
  admin: '/portal/admin',
  caregiver: '/portal/caregiver',
};

const HOME_LABEL: Record<string, string> = {
  patient: 'My health',
  nurse: 'My patients',
  physician: 'My patients',
  pharmacist: 'Pharmacy',
  coordinator: 'Scheduling',
  admin: 'Overview',
  caregiver: 'My family',
};

export const ROLE_LABEL: Record<string, string> = {
  patient: 'Patient',
  nurse: 'Nurse',
  physician: 'Physician',
  pharmacist: 'Pharmacist',
  coordinator: 'Care coordinator',
  admin: 'Admin',
  caregiver: 'Family caregiver',
};

export function homeFor(role: string): string {
  return ROLE_HOME[role] || '/';
}

export function roleLabel(role: string): string {
  return ROLE_LABEL[role] || role || 'Unknown role';
}

type Rule = (p: Set<string>, me: Me) => boolean;

// Who may open the staff pages that have no role check of their own: the page shows the shared denied state
// (components/RoleDenied.tsx, RoleGate) to anyone else, before it fetches anything.
export const ROUTE_ACCESS: Record<string, Rule> = {
  // totals and model metrics: GET /stats answers physician, nurse and admin only (STATS_ROLES in backend/app/main.py)
  '/dashboard': p => p.has('view_clinical') || p.has('view_deidentified'),
  // clinical roles, and the admin's de-identified list (MRN and "Hidden"; the server shapes the rows)
  '/dashboard/patients': p => p.has('view_clinical') || p.has('view_deidentified'),
  '/alerts': (p, me) => p.has('view_alerts') && p.has('view_clinical') && !me.visibility?.deidentified,
  // one patient's record, shaped by the role's view on the server (de-identified for the admin); never a patient
  '/patient/[id]': p => p.has('view_patients'),
};

export function canOpen(me: Me, route: string): boolean {
  const rule = ROUTE_ACCESS[route];
  return !rule || rule(new Set(me.permissions || []), me);
}

// Each extra item and the permission (from ROLE_PERMISSIONS in backend/app/services/auth.py) it needs.
const EXTRA_ITEMS: { href: string; label: string; needs: Rule }[] = [
  { href: '/dashboard/patients', label: 'Patient search', needs: p => p.has('view_clinical') },
  { href: '/alerts', label: 'Alerts', needs: ROUTE_ACCESS['/alerts'] },
  // FR-3.3.4: alerts routed by severity to physician, nurse and coordinator; the admin sees them by MRN
  { href: '/care-alerts', label: 'Care-team alerts', needs: p => p.has('view_alerts') },
  // the de-identified role reviews decisions in Oversight and never approves, so /approvals is not its page
  { href: '/approvals', label: 'Approvals', needs: (p, me) => p.has('view_scheduling') && !me.visibility?.deidentified },
  { href: '/prescriptions', label: 'Prescriptions', needs: p => p.has('classify_prescriptions') },
  { href: '/oversight', label: 'Oversight', needs: p => p.has('view_oversight') },
  { href: '/admin?tab=audit', label: 'Audit log', needs: p => p.has('view_audit') },
  { href: '/admin', label: 'Models', needs: p => p.has('view_admin') },
];

export function navItems(me: Me | null): NavItem[] {
  if (!me || !ROLE_HOME[me.role]) return [];
  const perms = new Set(me.permissions || []);
  return [
    { href: homeFor(me.role), label: HOME_LABEL[me.role] },
    ...EXTRA_ITEMS.filter(i => i.needs(perms, me)).map(({ href, label }) => ({ href, label })),
  ];
}

export function can(me: Me | null, permission: string): boolean {
  return !!me && (me.permissions || []).includes(permission);
}

// Demo logins (password = username), in the order of _DEMO_ACCOUNTS in backend/app/services/auth.py.
export const DEMO_ACCOUNTS: { role: string; users: string[] }[] = [
  { role: 'physician', users: ['physician', 'dr.patel'] },
  { role: 'nurse', users: ['nurse', 'rn.williams'] },
  { role: 'pharmacist', users: ['pharmacist', 'ph.chen'] },
  { role: 'coordinator', users: ['coordinator'] },
  { role: 'admin', users: ['admin'] },
  { role: 'patient', users: ['patient1', 'patient2', 'patient3'] },
  { role: 'caregiver', users: ['caregiver1'] },
];

// A shared public demo login (password = username). Some actions are hidden for them on screen.
const DEMO_USERNAMES = new Set(DEMO_ACCOUNTS.flatMap(a => a.users));
export function isDemoUsername(username: string | undefined | null): boolean {
  return !!username && DEMO_USERNAMES.has(username);
}
