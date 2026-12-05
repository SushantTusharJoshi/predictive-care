import { beforeEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { ReliancePanel } from '../components/admin/ReliancePanel';
import CaregiverAccess from '../components/portal/CaregiverAccess';
import { admin } from '../e2e/fixtures/admin';
import { patient } from '../e2e/fixtures/patient';
import type { Fixture } from '../e2e/fixtures/types';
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
  });
});
