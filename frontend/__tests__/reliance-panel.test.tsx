import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { ReliancePanel, TOO_FEW } from '../components/admin/ReliancePanel';
import OversightPage from '../app/oversight/page';

vi.mock('../components/Nav', () => ({ default: () => null }));

// Research seed (reliance): the admin's Reliance panel on the Oversight page, from GET /oversight/reliance.

const DATA = {
  total_decisions: 31, outcome_unknown: 4, data_latest: '2026-06-01',
  rules: { right: 'the model said yes at or above the threshold and the outcome matched', min_decisions: 10 },
  groups: {
    viewed: { decisions: 20, overrides: 5, override_rate: 0.25, timed_decisions: 18, median_seconds: 41.5 },
    not_viewed: { decisions: 10, overrides: 1, override_rate: 0.1, timed_decisions: 9, median_seconds: null },
    not_recorded: { decisions: 1, overrides: 1, override_rate: null, timed_decisions: 0, median_seconds: null },
  },
  by_model_correctness: {
    model_right: { decisions: 12, followed: 9, follow_rate: 0.75 },
    model_wrong: { decisions: 3, followed: 3, follow_rate: null },
  },
};

function stub(body: unknown, status = 200) {
  const fetchMock = vi.fn(async (_input: RequestInfo | URL) => new Response(JSON.stringify(body), { status,
    headers: { 'Content-Type': 'application/json' } }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('ReliancePanel', () => {
  it('shows rates and medians, and too few decisions for small counts', async () => {
    localStorage.setItem('token', 't');
    const fetchMock = stub(DATA);
    render(<ReliancePanel />);
    const groups = await screen.findByRole('table', { name: /override rate and decision time/i });
    const viewed = within(groups).getByRole('row', { name: /explanation viewed/i });
    expect(viewed.textContent).toContain('25.0%');
    expect(viewed.textContent).toContain('41.5 s (18 timed)');
    const notViewed = within(groups).getByRole('row', { name: /explanation not viewed/i });
    expect(notViewed.textContent).toContain('10.0%');
    expect(notViewed.textContent).toContain(TOO_FEW);   // 9 timed decisions: no median
    expect(within(groups).getByRole('row', { name: /not recorded/i }).textContent).toContain(TOO_FEW);

    const correct = screen.getByRole('table', { name: /follow rate when the model was right/i });
    expect(within(correct).getByRole('row', { name: /model was right/i }).textContent).toContain('75.0%');
    expect(within(correct).getByRole('row', { name: /model was wrong/i }).textContent).toContain(TOO_FEW);
    expect(screen.getByText(/31 decisions in all; 4 recommendation decisions without a known outcome/)).toBeTruthy();
    expect(new URL(String(fetchMock.mock.calls[0][0])).pathname).toBe('/oversight/reliance');
  });

  it('says so when the figures cannot be loaded', async () => {
    localStorage.setItem('token', 't');
    stub({ detail: 'Forbidden' }, 403);
    render(<ReliancePanel />);
    expect(await screen.findByText('The reliance figures could not be loaded.')).toBeTruthy();
  });

  it('sits on the admin Oversight page', async () => {
    localStorage.setItem('token', 't');
    localStorage.setItem('role', 'admin');
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const path = new URL(String(input)).pathname;
      const body = path === '/oversight/reliance' ? DATA
        : { against_model: [], overdue: [], flags: [], overdue_days: 3, can_flag: true, reason_categories: [] };
      return new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }));
    render(<OversightPage />);
    expect(await screen.findByRole('heading', { name: 'Reliance on the model (research seed)' })).toBeTruthy();
    expect(await screen.findByRole('table', { name: /follow rate when the model was right/i })).toBeTruthy();
  });
});
