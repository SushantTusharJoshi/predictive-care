'use client';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, api, isForbidden } from '../../lib/api';
import { can, type Me } from '../../lib/roles';
import { pretty } from './PortalPage';
import {
  Alert, Badge, Button, Card, Checkbox, Cluster, DataTable, Dialog, Field, Input, Select, Skeleton, Stack, Textarea,
  type Column, type Tone,
} from '../ui';

// "Prescriptions from patients": photos patients sent from their portal, read by the prescription reader and
// waiting for a decision (GET /prescriptions/patient-uploads). Confirm adds the medicine and its dose reminders
// to the patient's record (POST .../{id}/confirm); Decline (the reject route) closes it with a reason the patient sees
// (POST .../{id}/reject). Both are shown only with review_patient_prescriptions; a row the reader flagged
// needs the "I checked" box before it can be confirmed (the server refuses it otherwise).
type Fields = { drug_name?: string | null; strength?: string | null; dose?: string | null; frequency?: string | null };
type Upload = {
  id: number; patient_id: string; mrn: string; patient_name: string; fields: Fields; label: string;
  needs_review: boolean; flagged: boolean; created_at: string | null;
};

const HOW_OFTEN = [
  { value: 'once_daily', label: 'Once a day (8:00 AM)' },
  { value: 'twice_daily', label: 'Twice a day (8:00 AM and 8:00 PM)' },
];

const READING: Record<string, { text: string; tone: Tone }> = {
  valid: { text: 'Read, all checks passed', tone: 'success' },
  needs_clarification: { text: 'Check: unclear', tone: 'warning' },
  unsafe_dose: { text: 'Check: dose above limit', tone: 'danger' },
  expired: { text: 'Check: out of date', tone: 'danger' },
};

function medicine(f: Fields): string {
  const name = pretty(f.drug_name || '');
  return name ? name[0].toUpperCase() + name.slice(1) : 'Medicine not read';
}

function reading(u: Upload): { text: string; tone: Tone } {
  if (u.label === 'valid' && u.needs_review) return { text: 'Check: reader unsure', tone: 'warning' };
  return READING[u.label] || { text: pretty(u.label), tone: 'neutral' };
}

function failure(err: unknown): string {
  if (isForbidden(err)) return 'Your account cannot decide on this prescription.';
  if (err instanceof ApiError && err.status === 409) {
    return /flagged/.test(err.message) ? 'Tick the box to say you checked the flagged items.'
      : 'Someone already decided on this prescription.';
  }
  if (err instanceof ApiError && err.status === 422) return 'Add the medicine name and how often to take it.';
  return 'This could not be saved. Try again.';
}

export default function PrescriptionQueue({ me }: { me: Me }) {
  const [rows, setRows] = useState<Upload[] | null>(null);
  const [error, setError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [deciding, setDeciding] = useState<{ upload: Upload; action: 'confirm' | 'reject' } | null>(null);
  const [done, setDone] = useState('');
  const canDecide = can(me, 'review_patient_prescriptions');

  useEffect(() => {
    setError(false);
    setRows(null);
    api('/prescriptions/patient-uploads').then(r => setRows(r.uploads || [])).catch(() => setError(true));
  }, [attempt]);

  const decided = useCallback((upload: Upload, message: string) => {
    setRows(r => (r || []).filter(x => x.id !== upload.id));
    setDeciding(null);
    setDone(message);
  }, []);

  const columns: Column<Upload>[] = [
    { key: 'patient', header: 'Patient', rowHeader: true, minWidth: 170,
      render: u => (
        <Stack gap={1}>
          <span>{u.patient_name}</span>
          <span className="ui-text-sm ui-text-secondary ui-tabular">{u.mrn}</span>
        </Stack>
      ) },
    { key: 'medicine', header: 'Medicine read', minWidth: 190,
      render: u => (
        <Stack gap={1}>
          <span>{medicine(u.fields)}</span>
          <span className="ui-text-sm ui-text-secondary">
            {[u.fields.strength, u.fields.dose, u.fields.frequency ? pretty(u.fields.frequency) : '']
              .filter(Boolean).join(', ') || 'Dose not read'}
          </span>
        </Stack>
      ) },
    { key: 'reading', header: 'Reader result', minWidth: 170,
      render: u => { const r = reading(u); return <Badge tone={r.tone}>{r.text}</Badge>; } },
    { key: 'received', header: 'Received', minWidth: 110, render: u => (u.created_at || '').slice(0, 10) || '-' },
  ];
  if (canDecide) {
    columns.push({ key: 'decide', header: 'Decision', minWidth: 230,
      render: u => (
        <Cluster gap={2}>
          <Button variant="primary" icon="check" onClick={() => { setDone(''); setDeciding({ upload: u, action: 'confirm' }); }}
            aria-label={`Confirm ${medicine(u.fields)} for ${u.patient_name}`}>Confirm</Button>
          <Button icon="x" onClick={() => { setDone(''); setDeciding({ upload: u, action: 'reject' }); }}
            aria-label={`Decline ${medicine(u.fields)} for ${u.patient_name}`}>Decline</Button>
        </Cluster>
      ) });
  }

  return (
    <Card title="Prescriptions from patients"
      description="Photos patients sent from their portal. Nothing is added to a record until you confirm it.">
      <Stack gap={4}>
        {done && <Alert tone="success">{done}</Alert>}
        {error ? (
          <Alert tone="danger" title="Could not load prescriptions from patients"
            action={<Button icon="refresh" onClick={() => setAttempt(n => n + 1)}
              aria-label="Try again: prescriptions from patients">Try again</Button>}>
            The list is not available right now.
          </Alert>
        ) : !rows ? (
          <Skeleton label="Loading prescriptions from patients..." lines={3} height={44} />
        ) : (
          <DataTable caption="Prescriptions from patients, oldest first" captionHidden columns={columns} rows={rows}
            rowKey={u => String(u.id)} maxHeight={null}
            emptyTitle="No prescriptions waiting"
            emptyDescription="When a patient sends a photo of a new prescription, it appears here." />
        )}
      </Stack>
      {deciding?.action === 'confirm' && (
        <ConfirmUpload upload={deciding.upload} onClose={() => setDeciding(null)} onDone={decided} />
      )}
      {deciding?.action === 'reject' && (
        <RejectUpload upload={deciding.upload} onClose={() => setDeciding(null)} onDone={decided} />
      )}
    </Card>
  );
}

type DecideProps = { upload: Upload; onClose: () => void; onDone: (u: Upload, message: string) => void };

function ConfirmUpload({ upload, onClose, onDone }: DecideProps) {
  const f = upload.fields;
  const [drug, setDrug] = useState(f.drug_name || '');
  const [strength, setStrength] = useState(f.strength || '');
  const [dose, setDose] = useState(f.dose || '');
  const [often, setOften] = useState(HOW_OFTEN.some(o => o.value === f.frequency) ? String(f.frequency) : '');
  const [checked, setChecked] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const name = medicine(f);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!drug.trim() || !often) { setProblem('Add the medicine name and how often to take it.'); return; }
    if (upload.flagged && !checked) { setProblem('Tick the box to say you checked the flagged items.'); return; }
    setSaving(true);
    setProblem('');
    const body: Record<string, unknown> = { checked_flags: checked };
    if (drug.trim() !== (f.drug_name || '')) body.drug_name = drug.trim();
    if (strength.trim() !== (f.strength || '')) body.strength = strength.trim();
    if (dose.trim() !== (f.dose || '')) body.dose = dose.trim();
    if (often !== f.frequency) body.frequency = often;
    try {
      const r = await api(`/prescriptions/patient-uploads/${upload.id}/confirm`, { method: 'POST', body: JSON.stringify(body) });
      const times = (r.reminder_times || []).join(' and ');
      onDone(upload, `Confirmed. ${upload.patient_name} now has ${pretty(drug.trim())} with reminders at ${times}.`);
    } catch (err) {
      setProblem(failure(err));
      setSaving(false);
    }
  }

  return (
    <Dialog open onClose={onClose} title={`Confirm ${name} for ${upload.patient_name}`}
      description={`This adds the medicine and its dose reminders to ${upload.patient_name}'s record (${upload.mrn}). Correct anything the reader got wrong first.`}>
      <form onSubmit={submit} noValidate>
        <Stack gap={4}>
          {upload.flagged && (
            <Alert tone="warning" title={reading(upload).text}>
              Check the original prescription with the patient or prescriber before confirming.
            </Alert>
          )}
          <Field label="Medicine"><Input id="rx-confirm-drug" value={drug} onChange={e => setDrug(e.target.value)} /></Field>
          <Field label="Strength" optional><Input id="rx-confirm-strength" value={strength} onChange={e => setStrength(e.target.value)} /></Field>
          <Field label="Dose" optional><Input id="rx-confirm-dose" value={dose} onChange={e => setDose(e.target.value)} /></Field>
          <Field label="How often">
            <Select id="rx-confirm-often" value={often} onChange={e => setOften(e.target.value)}>
              <option value="">Choose how often</option>
              {HOW_OFTEN.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </Select>
          </Field>
          {upload.flagged && (
            <Checkbox label="I checked the flagged items" checked={checked} onChange={e => setChecked(e.target.checked)} />
          )}
          {problem && <Alert tone="danger">{problem}</Alert>}
          <Cluster gap={2}>
            <Button onClick={onClose} disabled={saving}>Cancel</Button>
            <Button type="submit" variant="primary" icon="check" loading={saving} loadingText="Confirming">
              Confirm and add reminders
            </Button>
          </Cluster>
        </Stack>
      </form>
    </Dialog>
  );
}

function RejectUpload({ upload, onClose, onDone }: DecideProps) {
  const [reason, setReason] = useState('');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const name = medicine(upload.fields);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (reason.trim().length < 3) { setProblem('Write a short reason the patient will read.'); return; }
    setSaving(true);
    setProblem('');
    try {
      await api(`/prescriptions/patient-uploads/${upload.id}/reject`, {
        method: 'POST', body: JSON.stringify({ reason: reason.trim() }),
      });
      onDone(upload, `Declined. ${upload.patient_name} will see your reason.`);
    } catch (err) {
      setProblem(failure(err));
      setSaving(false);
    }
  }

  return (
    <Dialog open onClose={onClose} title={`Decline ${name} for ${upload.patient_name}`}
      description="Nothing is added to the record. The patient sees your reason on their home page.">
      <form onSubmit={submit} noValidate>
        <Stack gap={4}>
          <Field label="Reason for the patient" error={problem || undefined}>
            <Textarea id="rx-reject-reason" value={reason} maxLength={500} onChange={e => setReason(e.target.value)} />
          </Field>
          <Cluster gap={2}>
            <Button onClick={onClose} disabled={saving}>Cancel</Button>
            <Button type="submit" variant="danger" icon="x" loading={saving} loadingText="Declining">
              Decline prescription
            </Button>
          </Cluster>
        </Stack>
      </form>
    </Dialog>
  );
}
