'use client';
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { api, isForbidden } from '../../lib/api';
import {
  Button, Checkbox, DateInput, Dialog, ErrorSummary, Field, Input, Select, Stack, datePartsToIso, errorFor,
  type DateParts, type FormError,
} from '../ui';
import { checkAllergyText } from './format';

// Small forms that record an event for one patient (an allergy is at the end of this file). The server writes the row and updates the patient's
// claim reliability in the same request (app/routers/clinical_events.py). Form rules 13 to 17: visible labels,
// submit never disabled at rest, an error summary that takes focus, inline errors, day / month / year dates.

function today(): DateParts {
  const d = new Date();
  return { day: String(d.getDate()), month: String(d.getMonth() + 1), year: String(d.getFullYear()) };
}

function localIso(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

// The date as YYYY-MM-DD, or the error to show for it.
function checkDate(parts: DateParts, what: string): { iso?: string; error?: string } {
  const iso = datePartsToIso(parts);
  if (!iso) return { error: `Enter the ${what} as day, month and year, for example 4 11 2026` };
  const d = new Date(`${iso}T00:00:00`);
  if (Number.isNaN(d.getTime()) || localIso(d) !== iso) return { error: `Enter a real date for the ${what}` };
  if (iso > localIso(new Date())) return { error: `The ${what} cannot be in the future` };
  return { iso };
}

function serverError(err: unknown, what: string): FormError {
  return { message: isForbidden(err) ? `Your role cannot record a ${what} for this patient.`
    : `The ${what} was not saved. Check your connection, then save again.` };
}

// Shared frame: the dialog, the summary, the form and its two buttons.
function RecordForm({ open, onClose, title, description, errors, tries, saving, submitLabel, onSubmit, children }: {
  open: boolean; onClose: () => void; title: string; description: string; errors: FormError[]; tries: number;
  saving: boolean; submitLabel: string; onSubmit: () => void; children: ReactNode;
}) {
  const formId = useId();
  function submit(e: FormEvent) { e.preventDefault(); onSubmit(); }
  return (
    <Dialog open={open} onClose={onClose} title={title} description={description}
      footer={<>
        <Button onClick={onClose}>Cancel</Button>
        <Button type="submit" form={formId} variant="primary" loading={saving} loadingText="Saving...">{submitLabel}</Button>
      </>}>
      <form id={formId} noValidate onSubmit={submit}>
        <Stack gap={4}>
          {errors.length > 0 && <ErrorSummary errors={errors} focusKey={tries} />}
          {children}
        </Stack>
      </form>
    </Dialog>
  );
}

export function RecordRefillDialog({ open, onClose, onSaved, patientId, medication }: {
  open: boolean; onClose: () => void; onSaved: () => void; patientId: string; medication: string;
}) {
  const [date, setDate] = useState<DateParts>(today);
  const [supply, setSupply] = useState('30');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [tries, setTries] = useState(0);
  const [saving, setSaving] = useState(false);

  async function save() {
    const d = checkDate(date, 'date the refill was dispensed');
    const days = Number(supply);
    const errs: FormError[] = [];
    if (d.error) errs.push({ field: 'refill-date-day', message: d.error });
    if (!/^\d+$/.test(supply.trim()) || days < 1 || days > 365) {
      errs.push({ field: 'refill-supply', message: 'Enter the days of supply as a whole number from 1 to 365' });
    }
    setErrors(errs);
    setTries(n => n + 1);
    if (errs.length) return;
    setSaving(true);
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/refills`, {
        method: 'POST', body: JSON.stringify({ medication_name: medication, refill_date: d.iso, supply_days: days }),
      });
      setErrors([]);
      onSaved();
    } catch (err) {
      setErrors([serverError(err, 'refill')]);
      setTries(n => n + 1);
    } finally {
      setSaving(false);
    }
  }

  return (
    <RecordForm open={open} onClose={onClose} title={`Record a refill of ${medication}`}
      description="The refill is added to the patient's record and checked against their dose answers."
      errors={errors} tries={tries} saving={saving} submitLabel="Save refill" onSubmit={save}>
      <DateInput id="refill-date" legend="Date dispensed" hint="For example 4 11 2026" value={date} onChange={setDate}
        error={errorFor(errors, 'refill-date-day')} />
      <Field label="Days of supply" hint="Usually 30, 60 or 90" error={errorFor(errors, 'refill-supply')}>
        <Input id="refill-supply" inputMode="numeric" aria-required="true" value={supply}
          onChange={e => setSupply(e.target.value)} />
      </Field>
    </RecordForm>
  );
}

const VISIT_TYPES = [
  { value: 'er', label: 'Emergency room' },
  { value: 'urgent_care', label: 'Urgent care' },
  { value: 'office_visit', label: 'Office visit' },
  { value: 'telehealth', label: 'Video or phone visit' },
];

export function RecordVisitDialog({ open, onClose, onSaved, patientId }: {
  open: boolean; onClose: () => void; onSaved: () => void; patientId: string;
}) {
  const [date, setDate] = useState<DateParts>(today);
  const [type, setType] = useState('er');
  const [reason, setReason] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [tries, setTries] = useState(0);
  const [saving, setSaving] = useState(false);

  async function save() {
    const d = checkDate(date, 'visit date');
    const errs: FormError[] = [];
    if (d.error) errs.push({ field: 'visit-date-day', message: d.error });
    if (!reason.trim()) errs.push({ field: 'visit-reason', message: 'Enter the reason for the visit, for example chest pain' });
    else if (reason.trim().length > 200) errs.push({ field: 'visit-reason', message: 'Shorten the reason to 200 characters or fewer' });
    setErrors(errs);
    setTries(n => n + 1);
    if (errs.length) return;
    setSaving(true);
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/encounters`, {
        method: 'POST', body: JSON.stringify({ encounter_date: d.iso, encounter_type: type, reason: reason.trim() }),
      });
      setErrors([]);
      setReason('');
      onSaved();
    } catch (err) {
      setErrors([serverError(err, 'visit')]);
      setTries(n => n + 1);
    } finally {
      setSaving(false);
    }
  }

  return (
    <RecordForm open={open} onClose={onClose} title="Record a visit"
      description="An emergency visit for a condition this patient has is checked against their dose answers."
      errors={errors} tries={tries} saving={saving} submitLabel="Save visit" onSubmit={save}>
      <DateInput id="visit-date" legend="Visit date" hint="For example 4 11 2026" value={date} onChange={setDate}
        error={errorFor(errors, 'visit-date-day')} />
      <Field label="Type of visit">
        <Select id="visit-type" aria-required="true" value={type} onChange={e => setType(e.target.value)}>
          {VISIT_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
        </Select>
      </Field>
      <Field label="Reason for the visit" hint="The main complaint or diagnosis, for example chest pain"
        error={errorFor(errors, 'visit-reason')}>
        <Input id="visit-reason" aria-required="true" value={reason} maxLength={250}
          onChange={e => setReason(e.target.value)} />
      </Field>
    </RecordForm>
  );
}

const SEVERITIES = [
  { value: '', label: 'Not known' },
  { value: 'mild', label: 'Mild' },
  { value: 'moderate', label: 'Moderate' },
  { value: 'severe', label: 'Severe' },
];

// An allergy for this patient (POST /patients/{id}/allergies). A clinician may instead record "no known drug
// allergies" when none are on file; a patient adds the allergies they know of.
export function RecordAllergyDialog({ open, onClose, onSaved, patientId, allowNoneKnown, audience }: {
  open: boolean; onClose: () => void; onSaved: () => void; patientId: string; allowNoneKnown: boolean;
  audience: 'clinician' | 'patient';
}) {
  const [substance, setSubstance] = useState('');
  const [reaction, setReaction] = useState('');
  const [severity, setSeverity] = useState('');
  const [noneKnown, setNoneKnown] = useState(false);
  const [errors, setErrors] = useState<FormError[]>([]);
  const [tries, setTries] = useState(0);
  const [saving, setSaving] = useState(false);
  const none = allowNoneKnown && noneKnown;

  async function save() {
    const errs: FormError[] = [];
    if (!none) {
      const s = checkAllergyText(substance, 'The substance', 100);
      if (!substance.trim()) errs.push({ field: 'allergy-substance', message: 'Enter the substance, for example penicillin' });
      else if (s) errs.push({ field: 'allergy-substance', message: s });
      const r = checkAllergyText(reaction, 'The reaction', 200);
      if (r) errs.push({ field: 'allergy-reaction', message: r });
    }
    setErrors(errs);
    setTries(n => n + 1);
    if (errs.length) return;
    setSaving(true);
    const body = none ? { no_known_allergies: true } : {
      substance: substance.trim(), ...(reaction.trim() ? { reaction: reaction.trim() } : {}),
      ...(severity ? { severity } : {}),
    };
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/allergies`, { method: 'POST', body: JSON.stringify(body) });
      setErrors([]);
      setSubstance(''); setReaction(''); setSeverity(''); setNoneKnown(false);
      onSaved();
    } catch (err) {
      setErrors([serverError(err, 'allergy')]);
      setTries(n => n + 1);
    } finally {
      setSaving(false);
    }
  }

  return (
    <RecordForm open={open} onClose={onClose} title={audience === 'patient' ? 'Add an allergy' : 'Record an allergy'}
      description={audience === 'patient' ? 'Your care team and pharmacist see it on your record.'
        : 'The allergy shows on the record and is checked against prescriptions the patient sends.'}
      errors={errors} tries={tries} saving={saving} submitLabel="Save allergy" onSubmit={save}>
      {allowNoneKnown && (
        <Checkbox id="allergy-none" label="No known drug allergies" checked={noneKnown}
          hint="Only when you have asked the patient and they know of none."
          onChange={e => setNoneKnown(e.target.checked)} />
      )}
      {!none && <>
        <Field label="Substance" hint="A medicine, food or material, for example penicillin or latex"
          error={errorFor(errors, 'allergy-substance')}>
          <Input id="allergy-substance" aria-required="true" value={substance} maxLength={120} autoComplete="off"
            onChange={e => setSubstance(e.target.value)} />
        </Field>
        <Field label="Reaction" optional hint="For example rash or swelling" error={errorFor(errors, 'allergy-reaction')}>
          <Input id="allergy-reaction" value={reaction} maxLength={220} autoComplete="off"
            onChange={e => setReaction(e.target.value)} />
        </Field>
        <Field label="Severity" optional>
          <Select id="allergy-severity" value={severity} onChange={e => setSeverity(e.target.value)}>
            {SEVERITIES.map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
          </Select>
        </Field>
      </>}
    </RecordForm>
  );
}
