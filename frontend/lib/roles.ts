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
};

const HOME_LABEL: Record<string, string> = {
  patient: 'My health',
  nurse: 'My patients',
  physician: 'My patients',
  pharmacist: 'Pharmacy',
  coordinator: 'Scheduling',
  admin: 'Overview',
};

export const ROLE_LABEL: Record<string, string> = {
  patient: 'Patient',
  nurse: 'Nurse',
  physician: 'Physician',
  pharmacist: 'Pharmacist',
  coordinator: 'Care coordinator',
  admin: 'Admin',
};

export function homeFor(role: string): string {
  return ROLE_HOME[role] || '/';
}

export function roleLabel(role: string): string {
  return ROLE_LABEL[role] || role || 'Unknown role';
}

// Each extra item and the permission (from ROLE_PERMISSIONS in backend/app/services/auth.py) it needs.
const EXTRA_ITEMS: { href: string; label: string; needs: (p: Set<string>, me: Me) => boolean }[] = [
  { href: '/dashboard/patients', label: 'Patient search', needs: p => p.has('view_clinical') },
  { href: '/alerts', label: 'Alerts', needs: (p, me) => p.has('view_alerts') && p.has('view_clinical') && !me.visibility?.deidentified },
  { href: '/approvals', label: 'Approvals', needs: p => p.has('view_scheduling') },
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
];
