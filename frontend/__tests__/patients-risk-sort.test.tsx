import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PatientsPage from '../app/dashboard/patients/page';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

// FR-3.3.1: roles that see model risk (view_predictions) can sort the patient list by each model target.

vi.mock('../components/Nav', () => ({ default: () => null }));
vi.mock('../components/RoleDenied', async (orig) => ({
  ...(await orig<typeof import('../components/RoleDenied')>()),
  RoleGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

beforeEach(() => { resetMe(); window.history.replaceState(null, '', '/'); });

const LIST = { patients: [], total: 0, page: 1, total_pages: 1 };

describe('sorting the patient list by model risk', () => {
  it('offers the physician each model target and sends it as sort_by', async () => {
    signIn('physician');
    const fetchMock = stubFetch({ '/patients': LIST, '/auth/me': meFor('physician') });
    render(<PatientsPage />);
    const select = await screen.findByRole('combobox', { name: 'Sort by' });
    await screen.findByRole('option', { name: 'ER visit risk, 30 days' });
    expect(screen.getByRole('option', { name: 'Care need risk, 90 days' })).toBeTruthy();
    fireEvent.change(select, { target: { value: 'er_visit_30d' } });
    await waitFor(() => {
      const urls = fetchMock.mock.calls.map(([u]) => new URL(String(u))).filter(u => u.pathname === '/patients');
      expect(urls.at(-1)!.searchParams.get('sort_by')).toBe('er_visit_30d');
    });
  });

  it('does not offer risk sorting to the nurse', async () => {
    signIn('nurse');
    const fetchMock = stubFetch({ '/patients': LIST, '/auth/me': meFor('nurse') });
    render(<PatientsPage />);
    await screen.findByRole('combobox', { name: 'Sort by' });
    await waitFor(() => expect(calls(fetchMock).some(c => c.path === '/auth/me')).toBe(true));
    expect(screen.queryByRole('option', { name: 'ER visit risk, 30 days' })).toBeNull();
  });
});
