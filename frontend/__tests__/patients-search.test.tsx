import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import PatientsPage from '../app/dashboard/patients/page';

// PC-F8: the patients page search box must send a full patient UUID untouched (so the
// API runs an exact-ID lookup) and a name such as "Abbe" as a name search.

vi.mock('../components/Nav', () => ({ default: () => null }));
// The role gate has its own tests (clinician-pages, RoleDenied); here the page is tested as an allowed role.
vi.mock('../components/RoleDenied', async (orig) => ({
  ...(await orig<typeof import('../components/RoleDenied')>()),
  RoleGate: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

const PATIENT_ID = '3f2a9c1e-7b4d-4e8a-9f10-2c6d8e4b5a71';

// Same rules as search_mode() in backend/app/data/database_pg.py, used here to show which
// search the API will run for the q value the page sent.
function searchMode(q: string): 'uuid' | 'uuid_prefix' | 'name' {
  const s = q.toLowerCase().trim();
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(s)) return 'uuid';
  if (/^[0-9a-f-]{4,36}$/.test(s) && /[0-9-]/.test(s)) return 'uuid_prefix';
  return 'name';
}

function mockFetch() {
  const fetchMock = vi.fn<typeof fetch>(async () => new Response(
    JSON.stringify({ patients: [], total: 0, page: 1, total_pages: 1 }),
    { status: 200, headers: { 'Content-Type': 'application/json' } },
  ));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function patientsRequests(fetchMock: ReturnType<typeof mockFetch>) {
  return fetchMock.mock.calls
    .map(([input]) => new URL(String(input)))
    .filter(url => url.pathname === '/patients');
}

async function searchFor(text: string) {
  const fetchMock = mockFetch();
  render(<PatientsPage />);
  const box = await screen.findByRole('textbox', { name: /search patients by name or patient id/i });
  await waitFor(() => expect(patientsRequests(fetchMock).length).toBeGreaterThan(0));

  fireEvent.change(box, { target: { value: text } });

  await waitFor(() => {
    const last = patientsRequests(fetchMock).at(-1)!;
    expect(last.searchParams.get('q')).toBe(text);
  });
  return patientsRequests(fetchMock).at(-1)!;
}

describe('patients page search (PC-F8)', () => {
  // the page sends signed-out visitors to sign-in, so these tests run signed in
  beforeEach(() => { localStorage.setItem('token', 'test-token'); });

  it('sends a full patient UUID unchanged, so the API runs an exact-ID search', async () => {
    const url = await searchFor(PATIENT_ID);

    expect(url.searchParams.get('q')).toBe(PATIENT_ID);
    expect(searchMode(url.searchParams.get('q')!)).toBe('uuid');
    expect(url.searchParams.get('page')).toBe('1');
  });

  it('sends a name such as "Abbe" as a name search, not an ID search', async () => {
    const url = await searchFor('Abbe');

    expect(url.searchParams.get('q')).toBe('Abbe');
    expect(searchMode(url.searchParams.get('q')!)).toBe('name');
    expect(url.searchParams.get('page')).toBe('1');
  });

  it('starts with an empty query before the user types', async () => {
    const fetchMock = mockFetch();
    render(<PatientsPage />);
    await waitFor(() => expect(patientsRequests(fetchMock).length).toBeGreaterThan(0));
    expect(patientsRequests(fetchMock)[0].searchParams.get('q')).toBe('');
  });
});
