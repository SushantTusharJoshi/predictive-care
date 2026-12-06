import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ReliancePanel } from '../components/admin/ReliancePanel';
import CaregiverAccess from '../components/portal/CaregiverAccess';
import CaregiverHome from '../components/portal/CaregiverHome';
import { FIXTURES } from '../e2e/fixtures';
import { admin } from '../e2e/fixtures/admin';
import { caregiver } from '../e2e/fixtures/caregiver';
import { patient } from '../e2e/fixtures/patient';
import type { Fixture } from '../e2e/fixtures/types';
import { PAGES } from '../e2e/pages';
import { FORBIDDEN_ROUTES, forbiddenKeys } from '../e2e/rbac';
import { resetMe } from '../lib/session';
import { signIn, stubFetch } from './helpers/portal';

// The UI audit (frontend/e2e, not in CI) answers every API call from e2e/fixtures and fails a page that calls a
// route with no fixture. These checks keep the fixtures in step with the panels added since: GET /oversight/reliance
// on /oversight (#135) and GET /patients/me/caregivers on /portal/patient (#137). Each body must also be one the panel
// renders, not its "could not be loaded" state.

function served(fixture: Fixture) {
  return Object.fromEntries(fixture.routes.filter(r => r.method === 'GET').map(r => [r.path, r.body]));
}

beforeEach(() => resetMe());

describe('UI audit fixtures', () => {
  it('the admin fixture answers GET /oversight/reliance with a body the Reliance panel shows', async () => {
    signIn('admin');
    const routes = served(admin);
    expect(routes['/oversight/reliance']).toBeTruthy();
    stubFetch(routes);
    render(<ReliancePanel />);
    expect(await screen.findByRole('table', { name: /override rate and decision time/i })).toBeTruthy();
    expect(screen.queryByText('The reliance figures could not be loaded.')).toBeNull();
  });

  it('the patient fixture answers GET /patients/me/caregivers with a body the caregiver card shows', async () => {
    signIn('patient');
    const routes = served(patient);
    expect(routes['/patients/me/caregivers']).toBeTruthy();
    stubFetch(routes);
    render(<CaregiverAccess />);
    expect(await screen.findByRole('list', { name: 'Caregivers' })).toBeTruthy();
    expect(screen.queryByText(/could not load your caregivers/)).toBeNull();
    expect(screen.getByRole('list', { name: 'Caregivers' }).textContent).toContain('Ended by the caregiver on Dec 2, 2026');
  });
});

describe('the caregiver page in the UI audit', () => {
  it('audits /portal/caregiver as a caregiver, with the confirmation open as its own state', () => {
    expect(FIXTURES.caregiver).toBe(caregiver);
    const mine = PAGES.filter(p => p.role === 'caregiver').map(p => p.path);
    expect(mine).toEqual(['/portal/caregiver', '/portal/caregiver#stop-seeing']);
  });

  it('the caregiver fixture answers both caregiver reads with bodies the caregiver page shows', async () => {
    signIn('caregiver');
    const routes = served(caregiver);
    expect(Object.keys(routes).sort()).toEqual(['/patients/:id/caregiver-summary', '/patients/me/caregiving']);
    const [person] = (routes['/patients/me/caregiving'] as any).patients;
    stubFetch({ '/patients/me/caregiving': routes['/patients/me/caregiving'],
      [`/patients/${person.patient_id}/caregiver-summary`]: routes['/patients/:id/caregiver-summary'] });
    render(<CaregiverHome />);
    expect(await screen.findByRole('list', { name: 'Upcoming reminders' })).toBeTruthy();
    expect(screen.getByRole('list', { name: 'Upcoming visits' })).toBeTruthy();
    expect(screen.getByRole('button', { name: `Stop seeing ${person.first_name}’s reminders` })).toBeTruthy();
    expect(screen.queryByText(/could not load/i)).toBeNull();
  });

  it('opens every staff and patient route as the caregiver, and the caregiver page as every other role (C6)', () => {
    for (const route of ['/patient/pt-0001', '/portal/patient', '/dashboard/patients', '/notifications', '/admin']) {
      expect(FORBIDDEN_ROUTES.caregiver).toContain(route);
    }
    for (const role of Object.keys(FIXTURES).filter(r => r !== 'caregiver')) {
      expect(FORBIDDEN_ROUTES[role]).toContain('/portal/caregiver');
    }
  });

  it('counts the caregiver page as checked for the two keys its own routes send by design, and nothing else', () => {
    const keys = forbiddenKeys('caregiver');
    expect(keys).not.toContain('first_name');
    expect(keys).not.toContain('upcoming_visits');
    for (const k of ['last_name', 'mrn', 'email', 'predictions', 'diagnoses', 'medications', 'adherence_summary']) {
      expect(keys).toContain(k);
    }
  });
});
