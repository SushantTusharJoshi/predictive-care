import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import AdminPage from '../app/admin/page';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// NFR-4.1.5: the admin Bias Audit tab shows the per-group AUC by age band, gender and insurance type from the
// training run's metrics, and names every pair of groups above the AUC gap.

vi.mock('../components/Nav', () => ({ default: () => null }));

const group = (g: string, auc: number | null, stable: boolean) => ({
  group: g, n: 200, positives: 40, observed_rate: 0.2, mean_predicted: 0.21, flagged_rate: 0.3, recall: 0.6,
  false_positive_rate: 0.2, roc_auc: auc, enough_data: true, auc_stable: stable,
});
const AUDIT = {
  slice: 'test', threshold: 0.18, max_auc_gap: 0.05, min_cases_for_stable_auc: 20, review_needed: true,
  dimensions: {
    age_band: { by: 'age_band', groups: [group('under 45', 0.72, true), group('65 to 79', 0.61, true), group('80 and over', null, false)],
      pairs: [{ groups: ['under 45', '65 to 79'], auc: [0.72, 0.61], gap: 0.11, flagged: true }],
      flagged: [{ groups: ['under 45', '65 to 79'], auc: [0.72, 0.61], gap: 0.11, flagged: true }], too_small: ['80 and over'] },
    gender: { by: 'gender', groups: [group('M', 0.66, true), group('not M (female or not recorded)', 0.65, true)],
      pairs: [{ groups: ['M', 'not M (female or not recorded)'], auc: [0.66, 0.65], gap: 0.01, flagged: false }], flagged: [], too_small: [] },
    insurance_type: { by: 'insurance_type', groups: [group('private', 0.66, true)], pairs: [], flagged: [], too_small: [] },
  },
};

function renderAdmin(metrics: unknown) {
  stubResizeObserver();
  signIn('admin');
  stubFetch({ '/auth/me': meFor('admin'), '/audit': [], '/models/metrics': metrics });
  return render(<AdminPage />);
}

describe('bias audit by demographic group', () => {
  it('flags the pair above the AUC gap and shows each dimension', async () => {
    renderAdmin({ care_need_90d: { auc: 0.66, bias_audit: AUDIT } });
    expect((await screen.findByText(/Bias review: 1 pair above the AUC gap/)).textContent).toContain('1 pair');
    expect(screen.getByText('Age band: under 45 (0.72) and 65 to 79 (0.61), gap 0.11')).toBeTruthy();
    expect(screen.getByRole('table', { name: /care need 90d: Age band/ })).toBeTruthy();
    expect(screen.getByRole('table', { name: /care need 90d: Gender/ })).toBeTruthy();
    expect(screen.getByRole('table', { name: /care need 90d: Insurance type/ })).toBeTruthy();
    expect(screen.getAllByText('Too few cases').length).toBe(1);
  });

  it('says when the loaded model has no demographic report yet', async () => {
    renderAdmin({ care_need_90d: { auc: 0.66 } });
    expect((await screen.findByText(/after the next training run/)).textContent).toContain('trained before this report existed');
  });

  it('shows race and ethnicity groups and flags a race pair above the gap', async () => {
    const audit = { ...AUDIT, dimensions: { ...AUDIT.dimensions,
      race: { by: 'race', groups: [group('white', 0.70, true), group('black', 0.62, true)],
        pairs: [{ groups: ['black', 'white'], auc: [0.62, 0.70], gap: 0.08, flagged: true }],
        flagged: [{ groups: ['black', 'white'], auc: [0.62, 0.70], gap: 0.08, flagged: true }], too_small: [] },
      ethnicity: { by: 'ethnicity', groups: [group('hispanic', 0.66, true), { ...group('not recorded', null, false), n: null,
        positives: null, flagged_rate: null, recall: null, false_positive_rate: null, suppressed: 'fewer than 11' }],
        pairs: [], flagged: [], too_small: ['not recorded'] } } };
    renderAdmin({ care_need_90d: { auc: 0.66, bias_audit: audit } });
    expect(await screen.findByText(/Bias review: 2 pairs above the AUC gap/)).toBeTruthy();
    expect(screen.getByText('Race: black (0.62) and white (0.7), gap 0.08')).toBeTruthy();
    expect(screen.getByRole('table', { name: /care need 90d: Race/ })).toBeTruthy();
    const eth = screen.getByRole('table', { name: /care need 90d: Ethnicity/ });
    expect(eth.textContent).toContain('fewer than 11');
  });
});
