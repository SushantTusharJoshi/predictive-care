'use client';
import { useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { Badge, Button, Card, ConfirmDialog, EmptyState, Stack } from '../ui';
import { RecordAllergyDialog } from './RecordDialogs';

export { checkAllergyText } from './format';

// A patient's allergies as the server sends them (GET /patients/{id} and /patients/me, field "allergies": the
// active entries; backend/app/routers/allergies.py). The field is absent for roles that may not see it.
export type AllergyEntry = {
  allergy_id: number; substance: string | null; reaction?: string | null; severity?: string | null;
  no_known_allergies?: boolean; source?: string; recorded_at?: string | null;
};

// One line for the identity strip. Nothing recorded reads "Not recorded", never "No known allergies": that is
// only said when someone recorded it explicitly.
export function allergySummary(allergies: unknown): string {
  if (!Array.isArray(allergies)) return 'Not recorded';
  const named = (allergies as AllergyEntry[]).filter(a => a.substance);
  if (named.length) return named.map(a => a.substance).join(', ');
  return allergies.some((a: AllergyEntry) => a.no_known_allergies) ? 'No known drug allergies' : 'Not recorded';
}

const SEVERITY: Record<string, string> = { mild: 'Mild', moderate: 'Moderate', severe: 'Severe' };

function detail(a: AllergyEntry, audience: 'clinician' | 'patient'): string {
  const parts = [a.reaction, a.severity ? `${SEVERITY[a.severity] || a.severity} reaction` : ''].filter(Boolean);
  const who = a.source === 'patient' ? (audience === 'patient' ? 'Added by you' : 'Reported by the patient')
    : (audience === 'patient' ? 'Added by your care team' : 'Recorded by a clinician');
  return [...parts, who].join('. ');
}

// The allergies card: the list, "Record an allergy" for roles that may add, and "Entered in error" for roles
// that may correct (an entry is never deleted). Saving reloads the record through onChanged.
export function AllergiesCard({ allergies, patientId, canRecord, canCorrect, audience, onChanged }: {
  allergies: AllergyEntry[] | undefined; patientId: string; canRecord: boolean; canCorrect: boolean;
  audience: 'clinician' | 'patient'; onChanged: () => void;
}) {
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<AllergyEntry | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const list = allergies || [];
  const named = list.filter(a => a.substance);
  const nkda = !named.length && list.some(a => a.no_known_allergies);
  const mine = audience === 'patient';

  async function markError() {
    if (!removing) return;
    setBusy(true);
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/allergies/${removing.allergy_id}/entered-in-error`,
        { method: 'POST' });
      setStatus('Marked entered in error. It no longer shows on the record.');
      onChanged();
    } catch (err) {
      setStatus(isForbidden(err) ? 'Your role cannot change this entry.' : 'Not saved. Check your connection, then try again.');
    } finally {
      setBusy(false);
      setRemoving(null);
    }
  }

  return (
    <Card title={mine ? 'My allergies' : 'Allergies'}
      actions={canRecord ? <Button icon="plus" onClick={() => { setStatus(''); setAdding(true); }}>
        {mine ? 'Add an allergy' : 'Record an allergy'}</Button> : undefined}>
      <Stack gap={3}>
        {named.length > 0 ? (
          <ul className="ui-list" aria-label={mine ? 'My allergies' : 'Recorded allergies'}>
            {named.map(a => (
              <li key={a.allergy_id} className="ui-list__item cl-allergy">
                <div>
                  <p className="cl-allergy__name">{a.substance}</p>
                  <p className="ui-text-secondary">{detail(a, audience)}</p>
                </div>
                {canCorrect && (
                  <Button variant="ghost" onClick={() => setRemoving(a)} aria-label={`Mark ${a.substance} entered in error`}>
                    Entered in error
                  </Button>
                )}
              </li>
            ))}
          </ul>
        ) : nkda ? (
          <p><Badge tone="info">No known drug allergies</Badge></p>
        ) : (
          <EmptyState icon="shield" title="Not recorded"
            description={mine ? 'No allergies are on your record yet. Add any you know of so your care team sees them.'
              : 'No allergies are recorded. This does not mean the patient has none.'} />
        )}
        {status && <p role="status">{status}</p>}
      </Stack>
      {canRecord && (
        <RecordAllergyDialog open={adding} onClose={() => setAdding(false)} patientId={patientId}
          allowNoneKnown={!mine && named.length === 0} audience={audience}
          onSaved={() => { setAdding(false); setStatus('Allergy saved.'); onChanged(); }} />
      )}
      <ConfirmDialog open={!!removing} title="Mark this allergy entered in error?"
        message={`${removing?.substance || 'This entry'} stops showing on the record. The entry is kept in the history.`}
        confirmLabel="Mark entered in error" loading={busy} onConfirm={markError} onCancel={() => setRemoving(null)} />
    </Card>
  );
}
