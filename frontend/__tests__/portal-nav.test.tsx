import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import Nav from '../components/Nav';
import LoginPage from '../app/page';
import { DEMO_ACCOUNTS, homeFor, navItems, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch } from './helpers/portal';

// PC-R1 portal: the nav is built from GET /auth/me, so each role sees only the items it may use.

const EXPECTED: Record<string, string[]> = {
  patient: ['My health'],
  nurse: ['My patients', 'Patient search', 'Alerts', 'Care-team alerts', 'Approvals'],
  physician: ['My patients', 'Patient search', 'Alerts', 'Care-team alerts', 'Approvals', 'Prescriptions'],
  pharmacist: ['Pharmacy', 'Prescriptions'],
  coordinator: ['Scheduling', 'Care-team alerts', 'Approvals'],
  admin: ['Overview', 'Care-team alerts', 'Oversight', 'Audit log', 'Models'],
  caregiver: ['My family'],
};

const HOMES: Record<string, string> = {
  patient: '/portal/patient', nurse: '/portal/care-team', physician: '/portal/care-team',
  pharmacist: '/portal/pharmacy', coordinator: '/portal/coordinator', admin: '/portal/admin',
  caregiver: '/portal/caregiver',
};

beforeEach(() => resetMe());

describe('role-aware navigation', () => {
  it.each(Object.keys(EXPECTED))('shows %s only its own items, its home first, and its role in the header', async role => {
    signIn(role);
    const fetchMock = stubFetch({ '/auth/me': meFor(role) });
    render(<Nav />);

    const nav = await screen.findByRole('navigation', { name: 'Main' });
    await waitFor(() => expect(screen.getByTestId('header-role')).toBeTruthy());
    const links = within(nav).getAllByRole('link').slice(1); // the first link is the logo
    expect(links.map(l => l.textContent)).toEqual(EXPECTED[role]);
    expect(links[0].getAttribute('href')).toBe(HOMES[role]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(new URL(String(fetchMock.mock.calls[0][0])).pathname).toBe('/auth/me');
  });

  it('labels the header with the role', async () => {
    signIn('pharmacist');
    stubFetch({ '/auth/me': meFor('pharmacist', 'ph.chen') });
    render(<Nav />);
    expect((await screen.findByTestId('header-role')).textContent).toBe('Pharmacist');
  });

  it('never links a role to a screen it lacks the permission for', () => {
    for (const role of Object.keys(EXPECTED)) {
      const hrefs = navItems(meFor(role)).map(i => i.href);
      if (role !== 'admin') expect(hrefs).not.toContain('/oversight');
      if (!['nurse', 'physician'].includes(role)) expect(hrefs).not.toContain('/dashboard/patients');
      if (role === 'patient') expect(hrefs).toEqual(['/portal/patient']);
    }
  });

  it('shows nothing for an unknown role', () => {
    expect(navItems({ ...meFor('patient'), role: 'machine' })).toEqual([]);
    expect(homeFor('machine')).toBe('/');
  });
});

describe('login quick logins', () => {
  it('lists every demo account, grouped by role', () => {
    render(<LoginPage />);
    const all = ['admin', 'physician', 'dr.patel', 'nurse', 'rn.williams', 'coordinator', 'pharmacist', 'ph.chen',
      'patient1', 'patient2', 'patient3', 'caregiver1'];
    expect(DEMO_ACCOUNTS.flatMap(g => g.users).sort()).toEqual([...all].sort());
    for (const group of DEMO_ACCOUNTS) {
      const box = screen.getByRole('group', { name: `${roleLabel(group.role)} demo logins` });
      expect(within(box).getAllByRole('button').map(b => b.textContent)).toEqual(group.users);
    }
  });
});
