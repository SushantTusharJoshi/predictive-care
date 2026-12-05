'use client';
import { useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { Alert, Button, Stack } from '../ui';
import { formatDate, pretty, sentence, targetLabel } from './format';

// FR-3.3.2: "Suggest follow-up" for one target. POST /patients/{id}/schedule-recommendation with that target creates a
// pending recommendation only; a clinician approves, changes or rejects it on the Approvals page, and nothing is booked
// here (FR-3.4.1). The page shows the button only to a role with create_recommendations that sees the scores.

export function SuggestFollowUp({ patientId, target }: { patientId: string; target: string }) {
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  async function suggest() {
    setSending(true);
    try {
      const r = await api(`/patients/${encodeURIComponent(patientId)}/schedule-recommendation`, {
        method: 'POST', body: JSON.stringify({ prediction_type: target }),
      });
      const specialty = r?.specialty ? `, ${pretty(r.specialty)}${r.specialty_from ? ` (from ${pretty(r.specialty_from)})` : ''}` : '';
      setResult({ ok: true, text: `Suggested: ${sentence(r?.visit_type)}${specialty}, ${formatDate(r?.window_start)} to `
        + `${formatDate(r?.window_end)}. It is pending clinician approval on the Approvals page; nothing is booked.` });
    } catch (err) {
      setResult({ ok: false, text: isForbidden(err) ? 'Your role cannot suggest a follow-up for this patient.'
        : 'The follow-up was not suggested. Try again.' });
    } finally {
      setSending(false);
    }
  }

  return (
    <Stack gap={3}>
      <div>
        {/* one suggestion per page load: a second click would queue a duplicate pending recommendation */}
        <Button icon="calendar" loading={sending} loadingText="Suggesting" onClick={suggest} disabled={result?.ok}
          aria-label={`Suggest follow-up for ${targetLabel(target)}`}>
          Suggest follow-up
        </Button>
      </div>
      {result && <Alert tone={result.ok ? 'success' : 'danger'}>{result.text}</Alert>}
    </Stack>
  );
}
