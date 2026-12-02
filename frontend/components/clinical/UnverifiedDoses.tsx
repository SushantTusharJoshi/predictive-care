'use client';
import { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Badge, Button, Card, Stack } from '../ui';
import { api } from '../../lib/api';
import { loadMe } from '../../lib/session';

// FR-3.2.4: "Yes" answers from patients below the trust threshold (backend/app/routers/dose_verifications.py).
// They count as not taken until a clinician confirms them here; rejecting keeps them not taken. Shown to roles
// with verify_doses (physician and nurse); the server checks the care team and the permission again.

export type UnverifiedDose = {
  verification_id: number; patient_id: string; mrn?: string | null; patient_name?: string;
  medication_name: string; event_date: string; evidence?: string; status: string;
};

export default function UnverifiedDoses() {
  const [items, setItems] = useState<UnverifiedDose[] | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  const [notice, setNotice] = useState('');

  const load = useCallback(() => {
    api('/care-alerts/unverified-doses').then(r => setItems(r.items || [])).catch(() => setItems(null));
  }, []);

  useEffect(() => {
    loadMe().then(me => { if ((me.permissions || []).includes('verify_doses')) load(); }).catch(() => {});
  }, [load]);

  async function decide(item: UnverifiedDose, decision: 'confirm' | 'reject') {
    setBusy(item.verification_id);
    setNotice('');
    try {
      await api(`/patients/${encodeURIComponent(item.patient_id)}/unverified-doses/${item.verification_id}/decision`, {
        method: 'POST', body: JSON.stringify({ decision }),
      });
      setNotice(decision === 'confirm' ? 'Confirmed: the dose now counts as taken.' : 'Rejected: the dose stays not taken.');
      load();
    } catch {
      setNotice('Could not save the review. It may have been reviewed already. Refresh and try again.');
    }
    setBusy(null);
  }

  if (items === null) return null;
  return (
    <Card title="Dose answers to review"
      description="Patients with a low trust score said they took these doses. They count as not taken until you confirm them.">
      <Stack gap={3}>
        {notice && <p role="status">{notice}</p>}
        {items.length === 0 ? <p>No dose answers are waiting for review.</p> : (
          <ul className="ui-list" aria-label="Dose answers to review">
            {items.map(i => (
              <li key={i.verification_id} className="ui-list__item">
                <Stack gap={2}>
                  <span>
                    <Link href={`/patient/${i.patient_id}`} className="ui-cell-link">{i.patient_name || i.mrn || 'Patient'}</Link>
                    {': '}{i.medication_name} on {i.event_date} <Badge tone="warning">Unverified, low confidence</Badge>
                  </span>
                  {i.evidence && <span className="ui-text-secondary ui-text-sm">Patient reported Yes; {i.evidence}</span>}
                  <span>
                    <Button variant="secondary" onClick={() => decide(i, 'confirm')} loading={busy === i.verification_id}
                      loadingText="Saving..." aria-label={`Confirm taken: ${i.medication_name}, ${i.patient_name || i.mrn || 'patient'}`}>
                      Confirm taken
                    </Button>{' '}
                    <Button variant="secondary" onClick={() => decide(i, 'reject')} disabled={busy === i.verification_id}
                      aria-label={`Reject: ${i.medication_name}, ${i.patient_name || i.mrn || 'patient'}`}>
                      Reject
                    </Button>
                  </span>
                </Stack>
              </li>
            ))}
          </ul>
        )}
      </Stack>
    </Card>
  );
}
