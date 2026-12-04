import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import { PredictionsSection } from '../components/clinical/PatientSections';
import { stubResizeObserver } from './helpers/portal';

// FR-3.1.5 candidate: the risk card's "Possible new conditions" section, shown only when the API sends
// next_conditions (NEXT_CONDITIONS_ENABLED); a response without the field shows nothing new.

const TITLE = 'Possible new conditions in the next 12 months';
const preds = { er_visit_30d: { probability: 0.3, risk_level: 'high', calibrated: true, threshold: 0.1, flagged: true } };

function renderCard(extra: Record<string, unknown>) {
  stubResizeObserver();
  return render(<PredictionsSection patient={{ patient_id: 'pt-1', predictions: preds, ...extra }} loadedAt={null}
    narrative={null} onNarrative={() => {}} canExplain={false} canSuggest={false} onRetry={() => {}} />);
}

describe('next conditions on the risk card', () => {
  it('shows nothing without the field (the default setting)', () => {
    renderCard({});
    expect(screen.queryByText(TITLE)).toBeNull();
  });

  it('lists the top groups with their score and evidence in plain words', () => {
    renderCard({ next_conditions: { available: true, window_days: 365, note: 'Candidate model on synthetic data.',
      groups: [
        { group: 'ckd', icd10: 'N18', name: 'chronic kidney disease', probability: 0.213,
          evidence: [{ input: 'has_hypertension', text: 'already has high blood pressure', shap_value: 0.4 }] },
        { group: 'copd', icd10: 'J44', name: 'COPD', probability: 0.05, evidence: [] },
      ] } });
    expect(screen.getByText(TITLE)).toBeTruthy();
    const items = screen.getAllByRole('listitem');
    expect(items[0].textContent).toContain('chronic kidney disease (N18), score 21.3%');
    expect(items[0].textContent).toContain('Raised most by: already has high blood pressure');
    expect(items[1].textContent).not.toContain('Raised most by');
    expect(screen.getByText('Candidate model on synthetic data.')).toBeTruthy();
  });

  it('says why when there is no prediction', () => {
    renderCard({ next_conditions: { available: false, reason: 'no verified next-conditions.pkl in the model directory' } });
    expect(screen.getByText('Not available: no verified next-conditions.pkl in the model directory.')).toBeTruthy();
  });
});
