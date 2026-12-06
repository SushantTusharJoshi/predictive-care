'use client';
import { useEffect, useId, useState, type FormEvent } from 'react';
import { ApiError, api, isForbidden } from '../../lib/api';
import { cardOpened, decisionSent, decisionTiming } from '../../lib/reliance';
import { Alert, Button, ErrorSummary, Field, Input, Select, Stack, Textarea, errorFor, type FormError } from '../ui';
import { targetLabel } from './format';

// FR-3.4.3 and FR-3.4.2: a clinician rates a score or overrides it with a documented reason. The forms call
// POST /patients/{id}/feedback and POST /patients/{id}/override, which hold the rules (override_predictions,
// care team, a reason of at least 5 characters for an override, values 0 to 1). The page shows the forms only to a
// role with override_predictions; a refusal from the server is still shown in the form.

export const MIN_REASON_CHARS = 5;   // backend/app/main.py MIN_REASON_CHARS
const RATINGS = [
  { value: 'correct', label: 'Correct' },
  { value: 'partially_correct', label: 'Partially correct' },
  { value: 'incorrect', label: 'Incorrect' },
];

// The server's 422 detail in words ("Value error, a reason of at least 5 characters is required ..."), else a plain line.
function serverMessage(err: unknown, what: string): string {
  if (isForbidden(err)) return `Your role cannot ${what} for this patient.`;
  if (err instanceof ApiError && err.status === 422) {
    try {
      const detail = JSON.parse(err.message)?.detail;
      const msgs = Array.isArray(detail) ? detail.map((d: any) => String(d?.msg || '')).filter(Boolean)
        : typeof detail === 'string' ? [detail] : [];
      if (msgs.length) return msgs.map(m => m.replace(/^Value error, /, '')).join('. ');
    } catch { /* not json */ }
  }
  return `Not saved. Check your connection, then save again.`;
}

const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

export function RatePrediction({ patientId, target }: { patientId: string; target: string }) {
  const id = useId();
  const [rating, setRating] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [tries, setTries] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState('');

  async function submit(e: FormEvent) {
    e.preventDefault();
    const errs: FormError[] = rating ? [] : [{ field: `${id}-rating`, message: 'Choose how correct this score is' }];
    setErrors(errs);
    setTries(n => n + 1);
    if (errs.length) return;
    setSaving(true);
    try {
      const res = await api(`/patients/${encodeURIComponent(patientId)}/feedback`, {
        method: 'POST', body: JSON.stringify({ prediction_type: target, rating, reason: reason.trim() }),
      });
      const label = RATINGS.find(r => r.value === (res?.rating || rating))?.label || rating;
      setSaved(`Rating saved: ${label}${reason.trim() ? `. Reason: ${reason.trim()}` : ''}.`);
      setErrors([]);
      setReason('');
    } catch (err) {
      setErrors([{ message: serverMessage(err, 'rate this score') }]);
      setTries(n => n + 1);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form noValidate onSubmit={submit} aria-label={`Rate the ${targetLabel(target)} score`}>
      <Stack gap={3}>
        {errors.length > 0 && <ErrorSummary errors={errors} focusKey={tries} />}
        <Field label="How correct is this score?" error={errorFor(errors, `${id}-rating`)}>
          {/* the visible label plus the target, so each card's rating control has its own name */}
          <Select id={`${id}-rating`} aria-label={`How correct is this score? ${targetLabel(target)}`} value={rating}
            onChange={e => setRating(e.target.value)}>
            <option value="">Choose a rating</option>
            {RATINGS.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
          </Select>
        </Field>
        <Field label="Why (optional)">
          <Textarea id={`${id}-reason`} maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />
        </Field>
        <div><Button type="submit" loading={saving} loadingText="Saving...">Save rating</Button></div>
        {saved && <Alert tone="success">{saved}</Alert>}
      </Stack>
    </form>
  );
}

export function OverridePrediction({ patientId, target, probability }:
  { patientId: string; target: string; probability: number }) {
  const id = useId();
  const [value, setValue] = useState('');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [tries, setTries] = useState(0);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState('');
  // research seed (reliance): the risk card is on screen, so the decision clock starts (lib/reliance.ts)
  useEffect(() => { cardOpened(patientId); }, [patientId]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const errs: FormError[] = [];
    const n = Number(value.trim().replace(/%$/, ''));
    if (!value.trim() || !Number.isFinite(n) || n < 0 || n > 100) {
      errs.push({ field: `${id}-value`, message: 'Enter the new risk as a percent from 0 to 100' });
    }
    if (reason.trim().length < MIN_REASON_CHARS) {
      errs.push({ field: `${id}-reason`, message: `Enter a reason of at least ${MIN_REASON_CHARS} characters` });
    }
    setErrors(errs);
    setTries(t => t + 1);
    if (errs.length) return;
    const overridden = Math.round(n * 10) / 1000;   // percent to 0..1, one decimal of a percent
    setSaving(true);
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/override`, {
        method: 'POST', body: JSON.stringify({ prediction_type: target, original_value: probability,
          overridden_value: overridden, reason: reason.trim(), ...decisionTiming(patientId) }),
      });
      decisionSent(patientId);
      setSaved(`Override saved: ${pct(probability)} changed to ${pct(overridden)}. Reason: ${reason.trim()}. `
        + 'The model score above is unchanged; the override is kept with the record for review and retraining.');
      setErrors([]);
      setValue('');
      setReason('');
    } catch (err) {
      setErrors([{ message: serverMessage(err, 'override this score') }]);
      setTries(t => t + 1);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form noValidate onSubmit={submit} aria-label={`Override the ${targetLabel(target)} score`}>
      <Stack gap={3}>
        {errors.length > 0 && <ErrorSummary errors={errors} focusKey={tries} />}
        <Field label="Your risk estimate (percent)" hint={`The model says ${pct(probability)}. Enter 0 to 100.`}
          error={errorFor(errors, `${id}-value`)}>
          <Input id={`${id}-value`} inputMode="decimal" aria-required="true" value={value}
            onChange={e => setValue(e.target.value)} />
        </Field>
        <Field label="Reason for the override" hint={`Required, at least ${MIN_REASON_CHARS} characters.`}
          error={errorFor(errors, `${id}-reason`)}>
          <Textarea id={`${id}-reason`} aria-required="true" maxLength={500} value={reason}
            onChange={e => setReason(e.target.value)} />
        </Field>
        <div><Button type="submit" loading={saving} loadingText="Saving...">Save override</Button></div>
        {saved && <Alert tone="success">{saved}</Alert>}
      </Stack>
    </form>
  );
}
