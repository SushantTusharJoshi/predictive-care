import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import TwoFactorPage from '../app/account/two-factor/page';
import { api, ApiError, MFA_SETUP_REQUIRED, TWO_FACTOR_PAGE } from '../lib/api';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch } from './helpers/portal';

// Two-factor sign-in is required for real staff (NFR-4.3.2): until a real staff account enrols, every staff route
// answers 403 MFA_SETUP_REQUIRED (backend/app/services/auth.py), and any page then goes to the setup page.

const assign = vi.fn();

function replies(status: number, body: unknown) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })));
}

function at(pathname: string) {
  Object.defineProperty(window, 'location', {
    value: { origin: 'http://localhost', pathname, search: '', set href(v: string) { assign(v); } },
    writable: true, configurable: true,
  });
}

beforeEach(() => { resetMe(); assign.mockReset(); at('/dashboard'); });
afterEach(() => { vi.restoreAllMocks(); });

describe('the setup-required 403', () => {
  it('uses the same message as the server', () => {
    const src = readFileSync(resolve(__dirname, '../../backend/app/services/auth.py'), 'utf8');
    expect(src).toContain(`MFA_SETUP_REQUIRED = "${MFA_SETUP_REQUIRED}"`);
  });

  it('sends any page to the setup page and still hands back the 403', async () => {
    replies(403, { detail: MFA_SETUP_REQUIRED });
    const err = await api('/patients').catch(e => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(403);
    expect(assign).toHaveBeenCalledWith(TWO_FACTOR_PAGE);
  });

  it('does not reload the setup page itself', async () => {
    at(TWO_FACTOR_PAGE);
    replies(403, { detail: MFA_SETUP_REQUIRED });
    await api('/patients').catch(() => undefined);
    expect(assign).not.toHaveBeenCalled();
  });

  it('leaves any other 403 to the page, as before', async () => {
    replies(403, { detail: 'Your role is not authorized for this action' });
    const err = await api('/patients').catch(e => e);
    expect(err.status).toBe(403);
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('setup page', () => {
  it('says two-factor is required for a staff account that has not set it up', async () => {
    signIn('physician');
    stubFetch({
      '/auth/mfa/status': { applies: true, enrolled: false, pending: false, key_configured: true },
      '/auth/me': { ...meFor('physician', 'dr.kim'), demo: false },
    });
    render(<TwoFactorPage />);
    expect((await screen.findByText(/Staff accounts need two-factor sign-in/)).textContent)
      .toContain('Set it up to use the staff pages');
    expect(screen.queryByText(/Only your password protects this account/)).toBeNull();
  });
});
