import { describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import AdminPage from '../app/admin/page';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// Research seed: the admin Bias Audit tab shows selection rate and true positive rate per group, the largest gap per
// dimension, a flag above 0.05, and "Too few cases" for a group under 30 positives (backend parity_gaps).

vi.mock('../components/Nav', () => ({ default: () => null }));

const group = (g: string) => ({
  group: g, n: 200, positives: 40, observed_rate: 0.2, mean_predicted: 0.21, flagged_rate: 0.3, recall: 0.6,
  false_positive_rate: 0.2, roc_auc: 0.66, enough_data: true, auc_stable: true,
});
const dim = (by: string, groups: string[], parity?: unknown) => ({
  by, groups: groups.map(group), pairs: [], flagged: [], too_small: [], ...(parity ? { parity } : {}),
});
const AGE_PARITY = {
  min_positives: 30, max_gap: 0.05,
  groups: [
    { group: 'under 45', enough_cases: true, selection_rate: 0.22, true_positive_rate: 0.61 },
    { group: '65 to 79', enough_cases: true, selection_rate: 0.30, true_positive_rate: 0.64 },
    { group: '80 and over', enough_cases: false, selection_rate: null, true_positive_rate: null, note: 'too few cases' },
  ],
  selection_rate_gap: { gap: 0.08, highest: '65 to 79', lowest: 'under 45', flagged: true },
  true_positive_rate_gap: { gap: 0.03, highest: '65 to 79', lowest: 'under 45', flagged: false },
};
const GENDER_PARITY = {
  min_positives: 30, max_gap: 0.05,
  groups: [{ group: 'M', enough_cases: true, selection_rate: 0.3, true_positive_rate: 0.6 }],
  selection_rate_gap: null, true_positive_rate_gap: null,
};
const audit = (withParity: boolean) => ({
  slice: 'test', threshold: 0.18, max_auc_gap: 0.05, min_cases_for_stable_auc: 20, review_needed: false,
  dimensions: {
    age_band: dim('age_band', ['under 45', '65 to 79'], withParity ? AGE_PARITY : undefined),
    gender: dim('gender', ['M'], withParity ? GENDER_PARITY : undefined),
  },
});

function renderAdmin(metrics: unknown) {
  stubResizeObserver();
  signIn('admin');
  stubFetch({ '/auth/me': meFor('admin'), '/audit': [], '/models/metrics': metrics });
  return render(<AdminPage />);
}

describe('selection rate and true positive rate by group', () => {
  it('shows the largest gap per dimension and flags one above 0.05', async () => {
    renderAdmin({ care_need_90d: { auc: 0.66, bias_audit: audit(true) } });
    const gaps = await screen.findByRole('table', { name: /care need 90d: selection rate and true positive rate gaps/ });
    const age = within(gaps).getByRole('row', { name: /Age band/ });
    expect(age.textContent).toContain('0.080 (65 to 79 highest, under 45 lowest)');
    expect(age.textContent).toContain('Above 0.05');
    expect(age.textContent).toContain('0.030');
    expect(within(gaps).getByRole('row', { name: /Gender/ }).textContent).toContain('Fewer than two groups to compare');
    expect(screen.getByText('Age band: selection rate gap 0.080 between 65 to 79 and under 45')).toBeTruthy();
  });

  it('shows rates per group and "Too few cases" under 30 positives, never a number', async () => {
    renderAdmin({ care_need_90d: { auc: 0.66, bias_audit: audit(true) } });
    const table = await screen.findByRole('table', { name: /care need 90d: selection rate and true positive rate by group/ });
    expect(within(table).getByRole('row', { name: /under 45/ }).textContent).toContain('22.0%');
    expect(within(table).getByRole('row', { name: /under 45/ }).textContent).toContain('61.0%');
    const small = within(table).getByRole('row', { name: /80 and over/ });
    expect(within(small).getAllByText('Too few cases').length).toBe(2);
    expect(small.textContent).not.toMatch(/\d%/);
  });

  it('says when the loaded model was trained before these rates existed', async () => {
    renderAdmin({ care_need_90d: { auc: 0.66, bias_audit: audit(false) } });
    expect(await screen.findByText(/trained before they were reported/)).toBeTruthy();
    expect(screen.queryByRole('table', { name: /selection rate and true positive rate gaps/ })).toBeNull();
  });
});
