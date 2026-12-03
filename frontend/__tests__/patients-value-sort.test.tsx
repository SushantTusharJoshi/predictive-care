import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PatientsPage from '../app/dashboard/patients/page';
import { resetMe } from '../lib/session';
import { calls, meFor, signIn, stubFetch } from './helpers/portal';

// FR-3.3.1: adherence sort for roles with view_adherence, trust-score sort for roles with view_trust_scores.

vi.mock('../components/Nav', () => ({ default: () => null }));
vi.mock('../components/RoleDenied', async (orig) => ({
  ...(await orig<typeof import('../components/RoleDenied')>()),
  RoleGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

beforeEach(() => { resetMe(); window.history.replaceState(null, '', '/'); });

const LIST = { patients: [], total: 0, page: 1, total_pages: 1 };

async function open(role: string) {
  signIn(role);
  const fetchMock = stubFetch({ '/patients': LIST, '/auth/me': meFor(role) });
  render(<PatientsPage />);
  const select = await screen.findByRole('combobox', { name: 'Sort by' });
  await waitFor(() => expect(calls(fetchMock).some(c => c.path === '/auth/me')).toBe(true));
  return { fetchMock, select };
}

const lastSort = (fetchMock: ReturnType<typeof stubFetch>) => fetchMock.mock.calls.map(([u]) => new URL(String(u)))
  .filter(u => u.pathname === '/patients').at(-1)!.searchParams.get('sort_by');

describe('sorting the patient list by adherence and trust score', () => {
  it('offers the physician both and sends them as sort_by', async () => {
    const { fetchMock, select } = await open('physician');
    await screen.findByRole('option', { name: 'Doses taken, last 90 days' });
    expect(screen.getByRole('option', { name: 'Trust score (lowest medication)' })).toBeTruthy();
    fireEvent.change(select, { target: { value: 'adherence_rate_90d' } });
    await waitFor(() => expect(lastSort(fetchMock)).toBe('adherence_rate_90d'));
    fireEvent.change(select, { target: { value: 'trust_score' } });
    await waitFor(() => expect(lastSort(fetchMock)).toBe('trust_score'));
  });

  it('offers the nurse adherence but not trust score or model risk', async () => {
    await open('nurse');
    await screen.findByRole('option', { name: 'Doses taken, last 90 days' });
    expect(screen.queryByRole('option', { name: 'Trust score (lowest medication)' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'ER visit risk, 30 days' })).toBeNull();
  });

  it('offers the coordinator neither', async () => {
    await open('coordinator');
    expect(screen.queryByRole('option', { name: 'Doses taken, last 90 days' })).toBeNull();
    expect(screen.queryByRole('option', { name: 'Trust score (lowest medication)' })).toBeNull();
  });
});
