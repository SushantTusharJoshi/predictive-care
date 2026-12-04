'use client';
import { Alert } from '../ui';

// Research seed: a fairness note next to the SHAP factors, from the model version's own bias audit
// (backend/app/ml/fairness_note.py). It names each of the patient's groups with an AUC more than 0.05 below the
// model's overall AUC, or says the model version was not audited. An older response without the field shows nothing.
export type FairnessNoteData = {
  status: 'audited' | 'not_audited';
  text?: string;
  below: { dimension: string; group: string; auc: number; overall_auc: number; text: string }[];
};

export function FairnessNote({ note }: { note?: FairnessNoteData | null }) {
  if (!note) return null;
  if (note.status === 'not_audited') {
    return <p className="cl-source">{note.text || 'Not audited for this model version'}</p>;
  }
  if (!note.below?.length) return null;
  return (
    <Alert tone="warning" role={null}>
      {note.below.length === 1 ? note.below[0].text : (
        <ul>{note.below.map(b => <li key={b.dimension}>{b.text}</li>)}</ul>
      )}
    </Alert>
  );
}
