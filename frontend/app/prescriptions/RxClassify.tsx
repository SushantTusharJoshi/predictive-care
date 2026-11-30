'use client';
import { useEffect, useState } from 'react';
import { api, ApiError, isForbidden } from '../../lib/api';
import { Alert, Badge, Button, Card, DataTable, Field, Input, Stack, type Column, type Tone } from '../../components/ui';

// Stage B2: upload one prescription image, see the label, the calibrated confidence, the reasons and the fields
// read. When the reader was unsure or had to re-read a field the rules use, the result needs a pharmacist's
// review, shown apart from the label with what to check. Each field says whether it was read, the reader was
// unsure, or it could not be read (field_status), in words and an icon, never colour alone. The image goes to
// POST /prescriptions/classify as the request body and is not stored by the server.

export const MAX_BYTES = 5 * 1024 * 1024;
export const ACCEPTED = ['image/png', 'image/jpeg', 'image/webp'];

export type FieldState = { status: 'read' | 'unsure' | 'unreadable'; confidence: number };

export type RxResult = {
  label: string;
  confidence: number;
  reasons: string[];
  fields: Record<string, string | number | null>;
  field_confidence?: Record<string, number>;
  abstained: boolean;
  needs_review?: boolean;
  review_reasons?: string[];
  rereads?: string[];
  field_status?: Record<string, FieldState>;
  path?: string;
  page_found?: boolean;
  provider: string;
  disclaimer?: string;
};

const LABEL_TEXT: Record<string, string> = {
  valid: 'Valid',
  needs_clarification: 'Needs clarification',
  unsafe_dose: 'Unsafe dose',
  expired: 'Expired',
};
const LABEL_TONE: Record<string, Tone> = {
  valid: 'success', needs_clarification: 'warning', unsafe_dose: 'danger', expired: 'danger',
};
const FIELD_ORDER = ['drug_name', 'strength', 'dose', 'route', 'frequency', 'quantity', 'refills', 'date',
  'allergies', 'prescriber'];
const FIELD_TEXT: Record<string, string> = {
  drug_name: 'Drug', strength: 'Strength', dose: 'Dose', route: 'Route', frequency: 'How often',
  quantity: 'Quantity', refills: 'Refills', date: 'Date written', allergies: 'Allergies', prescriber: 'Prescriber',
};
// which field a re-read stands behind (the rows the reader re-reads)
const REREAD_FIELD: Record<string, string> = { date: 'date', dose: 'dose', strength: 'strength' };
const INPUT_ID = 'rx-image';
const ONLY_TYPES = 'Only PNG, JPEG and WebP images can be classified.';
// each status in words with its own icon (rule 23: word plus icon plus colour)
const STATUS: Record<FieldState['status'], { text: string; tone: Tone; icon: 'check-circle' | 'alert-triangle' | 'help-circle' }> = {
  read: { text: 'Read', tone: 'success', icon: 'check-circle' },
  unsure: { text: 'Unsure: check the paper', tone: 'warning', icon: 'alert-triangle' },
  unreadable: { text: 'Unreadable: check the paper', tone: 'warning', icon: 'help-circle' },
};
const SUMMARY_TEXT: Record<FieldState['status'], string> = {
  read: 'read', unsure: 'unsure, check the paper', unreadable: 'unreadable, check the paper',
};

export function checkFile(file: File | null): string {
  if (!file) return 'Choose a PNG, JPEG or WebP image first.';
  if (!ACCEPTED.includes(file.type)) return ONLY_TYPES;
  if (file.size > MAX_BYTES) return 'The image is larger than 5 MB.';
  return '';
}

type FieldRow = { key: string; value: string | number | null; reread: boolean; state?: FieldState };

// "Prescriber: read. Refills 0: read. Drug: unreadable, check the paper." A short value is named with its field.
export function fieldSummary(rows: FieldRow[]): string {
  return rows.filter(r => r.state).map(r => {
    const value = r.value == null || r.state!.status === 'unreadable' ? '' : String(r.value).replace(/_/g, ' ');
    const name = FIELD_TEXT[r.key] || r.key;
    const label = value && value.length <= 12 ? `${name} ${value}` : name;
    return `${label}: ${r.reread ? 're-read, check the paper' : SUMMARY_TEXT[r.state!.status]}.`;
  }).join(' ');
}

export function RxClassify() {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<RxResult | null>(null);
  const [fileError, setFileError] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  // the page title says when the last check failed (rule 15), so it is the first thing a screen reader hears
  useEffect(() => {
    document.title = `${fileError || error ? 'Error: ' : ''}Prescription check - PredictiveCare`;
  }, [fileError, error]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const problem = checkFile(file);
    if (problem) { setFileError(problem); setError(''); document.getElementById(INPUT_ID)?.focus(); return; }
    setFileError(''); setError(''); setResult(null); setBusy(true);
    try {
      const body = await api('/prescriptions/classify', {
        method: 'POST', body: file as File, headers: { 'Content-Type': (file as File).type },
      });
      setResult(body as RxResult);
    } catch (err) {
      if (isForbidden(err)) setError('Prescription classification is not available for your role.');
      else if (err instanceof ApiError && err.status === 413) setError('The image is too large.');
      else if (err instanceof ApiError && err.status === 415) setError(ONLY_TYPES);
      else if (err instanceof ApiError && err.status === 429) setError('Too many requests. Try again in a minute.');
      else setError('The image could not be classified. Try again, or check the prescription by hand.');
    } finally {
      setBusy(false);
    }
  };

  // older answers carry no review flag: an abstained answer always needs one
  const review = result ? (result.needs_review ?? result.abstained) : false;
  const reviewReasons = result?.review_reasons?.length ? result.review_reasons
    : ['The reader was not confident enough to decide, so this prescription needs a manual check of every field.'];
  const reread = new Set((result?.rereads || []).map(r => REREAD_FIELD[r]).filter(Boolean));
  const fieldRows: FieldRow[] = result
    ? FIELD_ORDER.filter(f => f in result.fields).map(f => ({ key: f, value: result.fields[f], reread: reread.has(f),
      state: result.field_status?.[f] }))
    : [];
  const summary = fieldSummary(fieldRows);
  const columns: Column<FieldRow>[] = [
    { key: 'field', header: 'Field', rowHeader: true, render: r => <span className="ui-text-secondary">{FIELD_TEXT[r.key] || r.key}</span> },
    { key: 'value', header: 'Value read',
      render: r => (r.value == null || r.value === '' || r.state?.status === 'unreadable' ? <em className="ui-text-muted">not read</em>
        : <span className="ui-tabular">{String(r.value).replace(/_/g, ' ')}</span>) },
    { key: 'check', header: 'Status',
      render: r => {
        if (r.reread) return <Badge tone="warning" icon="eye">Re-read: check this</Badge>;
        if (!r.state) return <span className="ui-text-muted">As read</span>;
        const st = STATUS[r.state.status];
        return <Badge tone={st.tone} icon={st.icon} data-status={r.state.status}>{st.text}</Badge>;
      } },
  ];

  return (
    <Stack gap={6}>
      <Card title="Check a prescription image" titleAs="h2">
        <form aria-label="Classify a prescription" onSubmit={submit} noValidate>
          <Stack gap={4}>
            {(fileError || error) && (
              <Alert tone="danger" title={fileError ? 'Error: choose another image' : 'Error: the image was not checked'}>
                {fileError ? <a href={`#${INPUT_ID}`}>{fileError}</a> : error}
              </Alert>
            )}
            <Field label="Prescription image" hint="PNG, JPEG or WebP, up to 5 MB. The image is checked and then dropped, never stored."
              error={fileError || undefined}>
              <Input id={INPUT_ID} type="file" accept="image/png,image/jpeg,image/webp"
                onChange={e => { setFile(e.target.files?.[0] || null); setResult(null); setError(''); setFileError(''); }} />
            </Field>
            <div>
              <Button type="submit" variant="primary" loading={busy} loadingText="Classifying...">Classify</Button>
            </div>
          </Stack>
        </form>
      </Card>

      {result && (
        <Card title={review ? 'Suggested result, not yet confirmed' : 'Result'} className="ui-anim-enter">
          <Stack gap={5}>
            <Stack gap={2}>
              <div className="ui-cluster">
                <Badge tone={LABEL_TONE[result.label] || 'warning'} data-testid="rx-label">
                  {LABEL_TEXT[result.label] || result.label}
                </Badge>
                <span data-testid="rx-confidence" className="ui-text-secondary ui-tabular">
                  Confidence {Math.round(result.confidence * 100)}%
                </span>
                <span className="ui-text-muted ui-text-sm">Read by: {result.provider === 'local' ? 'the local reader' : result.provider}</span>
              </div>
              {(result.path === 'layout' || result.page_found) && (
                <p data-testid="rx-path" className="ui-text-muted ui-text-sm">
                  {result.page_found ? 'The paper was found in the photo and straightened. ' : ''}
                  {result.path === 'layout'
                    ? 'The rows were found by their printed labels, not by our own form\'s layout.' : ''}
                </p>
              )}
            </Stack>

            {review ? (
              <Alert tone="warning" title="Needs a pharmacist's review">
                <p>A pharmacist must confirm this result against the prescription before it is used. What to check:</p>
                <ul className="ui-rx-checks">
                  {reviewReasons.map(r => <li key={r}>{r}</li>)}
                </ul>
              </Alert>
            ) : (
              <p className="ui-text-secondary">
                Every field was read on the first pass with enough confidence. As with every prescription, a pharmacist
                or physician still checks it.
              </p>
            )}

            <div>
              <h3 className="ui-rx-subheading">Why this result</h3>
              <ul data-testid="rx-reasons" className="ui-rx-checks">
                {result.reasons.map(r => <li key={r}>{r}</li>)}
              </ul>
            </div>

            {summary && <p data-testid="rx-field-summary">{summary}</p>}

            <DataTable caption="Fields read" columns={columns} rows={fieldRows} rowKey={r => r.key} maxHeight={null}
              rowData={r => ({ 'data-flagged': r.reread || (r.state && r.state.status !== 'read') ? 'true' : undefined })}
              emptyTitle="No fields could be read from this image" />
          </Stack>
        </Card>
      )}

      <p data-testid="rx-disclaimer" className="ui-text-muted ui-text-sm">
        Synthetic prescriptions only. The dose limits are illustrative, not clinical guidance, and the result is a
        decision aid: a pharmacist or physician checks every prescription. Images are not stored.
      </p>
    </Stack>
  );
}
