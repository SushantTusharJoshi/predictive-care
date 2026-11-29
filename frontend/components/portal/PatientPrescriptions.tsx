'use client';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { ApiError, api, isForbidden } from '../../lib/api';
import { pretty } from './PortalPage';
import {
  Alert, Badge, Button, Card, EmptyState, ErrorSummary, Field, Icon, Input, Skeleton, Stack, errorFor, type FormError,
  type Tone,
} from '../ui';

// "Add a new prescription" on the patient's home. POST /patients/me/prescriptions sends the photo; the server
// reads it, keeps only what it read (never the image) and waits for a pharmacist. GET /patients/me/prescriptions
// lists the patient's own uploads with their status. Nothing is added to the record until a pharmacist confirms.
const MAX_BYTES = 5 * 1024 * 1024;
const TYPES = ['image/png', 'image/jpeg'];
const PHOTO = 'rx-photo';

const HOW_OFTEN: Record<string, string> = { once_daily: 'once a day', twice_daily: 'twice a day' };

type Fields = { drug_name?: string | null; strength?: string | null; dose?: string | null; frequency?: string | null };
export type Upload = {
  id: number; fields: Fields; status: 'pending' | 'confirmed' | 'rejected'; status_text: string;
  reject_reason: string | null; reminder_times: string[]; created_at: string | null;
};

const STATUS: Record<Upload['status'], { text: string; tone: Tone; icon: boolean | 'clock' }> = {
  pending: { text: 'Waiting for your pharmacist', tone: 'neutral', icon: 'clock' },
  confirmed: { text: 'Confirmed', tone: 'success', icon: true },
  rejected: { text: 'Not accepted', tone: 'warning', icon: true },
};

// "08:00" reads "8:00 AM"
function clock(t: string): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(t || '');
  if (!m) return t;
  const h = Number(m[1]);
  return `${h % 12 || 12}:${m[2]} ${h < 12 ? 'AM' : 'PM'}`;
}

function medicine(f: Fields): string {
  const name = pretty(f.drug_name || '');
  return name ? name[0].toUpperCase() + name.slice(1) : 'A prescription';
}

function plan(f: Fields): string {
  return [f.strength, f.dose, f.frequency ? HOW_OFTEN[f.frequency] || pretty(f.frequency) : '']
    .filter(Boolean).join(', ');
}

// What went wrong, tied to the photo field when choosing another file fixes it
function uploadError(err: unknown): FormError {
  if (isForbidden(err)) return { message: 'Your account cannot send prescriptions.' };
  if (err instanceof ApiError) {
    if (err.status === 413) return { field: PHOTO, message: 'This photo is larger than 5 MB. Choose a smaller file.' };
    if (err.status === 415 || err.status === 400) {
      return { field: PHOTO, message: 'We could not read this file. Choose a PNG or JPEG photo.' };
    }
    if (err.status === 429) return { message: 'Too many tries in a short time. Wait a minute and try again.' };
  }
  return { message: 'We could not send your photo. Try again in a moment.' };
}

function checkFile(f: File | null): FormError[] {
  if (!f) return [{ field: PHOTO, message: 'Choose a photo of your prescription.' }];
  if (!TYPES.includes(f.type)) return [{ field: PHOTO, message: 'Choose a PNG or JPEG photo.' }];
  if (f.size > MAX_BYTES) return [{ field: PHOTO, message: 'This photo is larger than 5 MB. Choose a smaller file.' }];
  return [];
}

export default function PatientPrescriptions() {
  const [uploads, setUploads] = useState<Upload[] | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [errors, setErrors] = useState<FormError[]>([]);
  const [failedTries, setFailedTries] = useState(0);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<Upload | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const load = useCallback(() => {
    setLoadError(false);
    setUploads(null);
    api('/patients/me/prescriptions').then(r => setUploads(r.uploads || [])).catch(() => setLoadError(true));
  }, []);

  useEffect(load, [load]);

  function fail(found: FormError[]) {
    setErrors(found);
    setFailedTries(n => n + 1);
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    setSent(null);
    const found = checkFile(file);
    if (found.length || !file) { fail(found); return; }
    setErrors([]);
    setSending(true);
    try {
      const row: Upload = await api('/patients/me/prescriptions', {
        method: 'POST', body: file, headers: { 'Content-Type': file.type },
      });
      setSent(row);
      setFile(null);
      if (input.current) input.current.value = '';
      setUploads(u => [row, ...(u || [])]);
    } catch (err) {
      fail([uploadError(err)]);
    } finally {
      setSending(false);
    }
  }

  return (
    <Card title="Add a new prescription"
      description="Send a photo of a new prescription. Your pharmacist checks it before it is added to your medicines.">
      <Stack gap={5}>
        <form onSubmit={send} noValidate>
          <Stack gap={3}>
            {errors.length > 0 && <ErrorSummary errors={errors} focusKey={failedTries} />}
            {/* no capture attribute: a phone offers both the camera and the photo library */}
            <Field label="Photo of your prescription" hint="A clear photo or scan, PNG or JPEG, up to 5 MB."
              error={errorFor(errors, PHOTO)}>
              <Input ref={input} id={PHOTO} type="file" accept="image/png,image/jpeg"
                aria-invalid={errorFor(errors, PHOTO) ? true : undefined}
                onChange={e => { setFile(e.target.files?.[0] ?? null); setErrors([]); setSent(null); }} />
            </Field>
            <div>
              <Button type="submit" variant="primary" icon="upload" loading={sending} loadingText="Sending">
                Send to my pharmacist
              </Button>
            </div>
          </Stack>
        </form>

        {sent && (
          <Alert tone="success" title="Sent. Waiting for your pharmacist.">
            {sent.fields.drug_name
              ? `We read: ${[medicine(sent.fields), plan(sent.fields)].filter(Boolean).join(', ')}. `
              : 'We could not read the medicine name; your pharmacist will check the photo details. '}
            You will see the reminder times here once it is confirmed.
          </Alert>
        )}

        <section aria-labelledby="rx-sent-heading">
          <h3 id="rx-sent-heading" className="ui-rx-sent__title">Prescriptions you sent</h3>
          {loadError ? (
            <Alert tone="danger" title="Your prescriptions are not available right now."
              action={<Button icon="refresh" onClick={load}>Try again</Button>}>
              This is a problem on our side. Try again in a moment.
            </Alert>
          ) : !uploads ? (
            <Skeleton label="Loading your prescriptions..." lines={2} height={44} />
          ) : uploads.length === 0 ? (
            <EmptyState icon="file" title="No prescriptions sent yet."
              description="After you send a photo, you can follow it here." />
          ) : (
            <ul className="ui-list ui-rx-sent">
              {uploads.map(u => {
                const st = STATUS[u.status] || STATUS.pending;
                return (
                  <li key={u.id} className="ui-list__item ui-dose">
                    <div className="ui-dose__text">
                      <h4 className="ui-dose__name">{medicine(u.fields)}</h4>
                      {plan(u.fields) && <p className="ui-dose__plan">{plan(u.fields)}</p>}
                      <Badge tone={st.tone} icon={st.icon}>{st.text}</Badge>
                      {u.status === 'confirmed' && u.reminder_times.length > 0 && (
                        <p className="ui-dose__schedule">
                          <Icon name="clock" size={18} />
                          <span>Reminder at {u.reminder_times.map(clock).join(' and ')}</span>
                        </p>
                      )}
                      {u.status === 'rejected' && u.reject_reason && (
                        <p className="ui-dose__plan">Reason: {u.reject_reason}</p>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </Stack>
    </Card>
  );
}
