'use client';
import { Card } from '../ui';

// FR-3.1.5 candidate: the top 3 condition groups the patient may be newly diagnosed with in the next 12 months
// (backend/app/ml/next_conditions.py). The API sends `next_conditions` only when NEXT_CONDITIONS_ENABLED is true,
// so with the default setting this renders nothing.
export type NextConditionsData = {
  available: boolean;
  reason?: string;
  window_days?: number;
  note?: string;
  groups?: { group: string; icd10: string; name: string; probability: number;
    evidence: { input: string; text: string; shap_value: number }[] }[];
};

export function NextConditions({ data }: { data?: NextConditionsData | null }) {
  if (!data) return null;
  return (
    <Card title="Possible new conditions in the next 12 months" titleAs="h2">
      {!data.available || !data.groups?.length ? (
        <p className="ui-text-secondary">Not available: {data.reason || 'no prediction for this patient'}.</p>
      ) : (
        <>
          <ol>
            {data.groups.map(g => (
              <li key={g.group}>
                {g.name} ({g.icd10}), score <span className="ui-tabular">{(Number(g.probability) * 100).toFixed(1)}%</span>
                {g.evidence.length > 0 && (
                  <span className="ui-text-secondary">. Raised most by: {g.evidence.map(e => e.text).join(', ')}</span>
                )}
              </li>
            ))}
          </ol>
          {data.note && <p className="cl-source">{data.note}</p>}
        </>
      )}
    </Card>
  );
}
