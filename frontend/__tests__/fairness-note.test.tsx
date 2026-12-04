import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import { PredictionsSection } from '../components/clinical/PatientSections';
import { stubResizeObserver } from './helpers/portal';

// Research seed: the risk card shows a fairness note next to the SHAP factors, from the model version's bias audit
// (backend/app/ml/fairness_note.py): a warning when the patient's group has an AUC more than 0.05 below overall,
// "Not audited for this model version" without an audit, and nothing for an older response without the field.

const LOW = 'This model is less accurate for age band 65 to 79 (AUC 0.62 vs 0.70 overall). Weigh this prediction with care.';
const base = { probability: 0.3, risk_level: 'high', calibrated: true, threshold: 0.1, flagged: true,
  top_features: [{ feature: 'age', shap_value: 0.2 }] };

function renderCard(predictions: Record<string, unknown>) {
  stubResizeObserver();
  return render(<PredictionsSection patient={{ patient_id: 'pt-1', predictions }} loadedAt={null} narrative={null}
    onNarrative={() => {}} canExplain={false} canSuggest={false} onRetry={() => {}} />);
}

describe('fairness note on the risk card', () => {
  it('warns when the patient group is less accurate than overall, inside that target card', () => {
    renderCard({
      er_visit_30d: { ...base, fairness_note: { status: 'audited', below: [{ dimension: 'age_band', group: '65 to 79',
        auc: 0.62, overall_auc: 0.70, text: LOW }] } },
      care_need_30d: { ...base, fairness_note: { status: 'audited', below: [] } },
    });
    expect(screen.getAllByText(LOW).length).toBe(1);
    // each target is its own card (a section named by its heading); the note sits in the first one only
    const cards = screen.getAllByRole('heading', { level: 2 }).map(h => h.closest('section') as HTMLElement);
    expect(cards.length).toBe(2);
    expect(within(cards[0]).getByText(LOW)).toBeTruthy();
    expect(within(cards[1]).queryByText(/less accurate/)).toBeNull();
    expect(screen.queryByText(/Not audited/)).toBeNull();
  });

  it('says when the model version has no bias audit', () => {
    renderCard({ er_visit_30d: { ...base, fairness_note: { status: 'not_audited', text: 'Not audited for this model version', below: [] } } });
    expect(screen.getByText('Not audited for this model version')).toBeTruthy();
  });

  it('lists every group below overall when there is more than one', () => {
    const race = { dimension: 'race', group: 'black', auc: 0.63, overall_auc: 0.7,
      text: 'This model is less accurate for race black (AUC 0.63 vs 0.70 overall). Weigh this prediction with care.' };
    renderCard({ er_visit_30d: { ...base, fairness_note: { status: 'audited', below: [
      { dimension: 'age_band', group: '65 to 79', auc: 0.62, overall_auc: 0.7, text: LOW }, race] } } });
    expect(screen.getAllByRole('listitem').map(li => li.textContent)).toEqual([LOW, race.text]);
  });

  it('shows nothing for an older response without the field, and the de-identified admin view keeps the note', () => {
    const { unmount } = renderCard({ er_visit_30d: base });
    expect(screen.queryByText(/less accurate|Not audited/)).toBeNull();
    unmount();
    // the admin's predictions come without SHAP detail (backend redact_predictions); the note still shows
    const { top_features: _drop, ...admin } = base;
    renderCard({ er_visit_30d: { ...admin, fairness_note: { status: 'not_audited', text: 'Not audited for this model version', below: [] } } });
    expect(screen.getByText('Not audited for this model version')).toBeTruthy();
    expect(screen.queryByRole('table', { name: /SHAP|factors/i })).toBeNull();
  });
});
