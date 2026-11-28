'use client';
import { useState } from 'react';
import { api, ApiError, isForbidden } from '../../lib/api';

// Stage B2: upload one prescription image, see the label, the calibrated confidence, the reasons and the fields
// read. The image goes to POST /prescriptions/classify as the request body and is not stored by the server.

export const MAX_BYTES = 5 * 1024 * 1024;
export const ACCEPTED = ['image/png', 'image/jpeg'];

export type RxResult = {
  label: string;
  confidence: number;
  reasons: string[];
  fields: Record<string, string | number | null>;
  field_confidence?: Record<string, number>;
  abstained: boolean;
  provider: string;
  disclaimer?: string;
};

const LABEL_TEXT: Record<string, string> = {
  valid: 'Valid',
  needs_clarification: 'Needs clarification',
  unsafe_dose: 'Unsafe dose',
  expired: 'Expired',
};
const LABEL_BADGE: Record<string, string> = {
  valid: 'badge-low', needs_clarification: 'badge-moderate', unsafe_dose: 'badge-high', expired: 'badge-high',
};
const FIELD_ORDER = ['drug_name', 'strength', 'dose', 'route', 'frequency', 'quantity', 'refills', 'date',
  'allergies', 'prescriber'];

export function checkFile(file: File | null): string {
  if (!file) return 'Choose a PNG or JPEG image first.';
  if (!ACCEPTED.includes(file.type)) return 'Only PNG and JPEG images can be classified.';
  if (file.size > MAX_BYTES) return 'The image is larger than 5 MB.';
  return '';
}

export function RxClassify() {
  const [file, setFile] = useState<File | null>(null);
  const [result, setResult] = useState<RxResult | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const problem = checkFile(file);
    if (problem) { setError(problem); return; }
    setError(''); setResult(null); setBusy(true);
    try {
      const body = await api('/prescriptions/classify', {
        method: 'POST', body: file as File, headers: { 'Content-Type': (file as File).type },
      });
      setResult(body as RxResult);
    } catch (err) {
      if (isForbidden(err)) setError('Prescription classification is not available for your role.');
      else if (err instanceof ApiError && err.status === 413) setError('The image is too large.');
      else if (err instanceof ApiError && err.status === 415) setError('Only PNG and JPEG images can be classified.');
      else if (err instanceof ApiError && err.status === 429) setError('Too many requests. Try again in a minute.');
      else setError('The image could not be classified.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <form aria-label="Classify a prescription" onSubmit={submit} className="card" style={{ display: 'grid', gap: 10 }}>
        <label style={{ fontSize: 13 }}>
          Prescription image (PNG or JPEG, up to 5 MB)
          <input aria-label="Prescription image" type="file" accept="image/png,image/jpeg"
            onChange={e => { setFile(e.target.files?.[0] || null); setResult(null); setError(''); }}
            style={{ display: 'block', marginTop: 6 }} />
        </label>
        <div>
          <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? 'Classifying...' : 'Classify'}</button>
        </div>
        {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
      </form>

      {result && (
        <section aria-label="Classification result" className="card" style={{ display: 'grid', gap: 12 }}>
          <div style={{ display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
            <span data-testid="rx-label" className={`badge ${LABEL_BADGE[result.label] || 'badge-moderate'}`}
              style={{ fontSize: 14 }}>
              {LABEL_TEXT[result.label] || result.label}
            </span>
            <span data-testid="rx-confidence" style={{ fontSize: 13, color: 'var(--tx2)' }}>
              Confidence {Math.round(result.confidence * 100)}%
            </span>
            <span style={{ fontSize: 12, color: 'var(--tx3)' }}>model: {result.provider}</span>
          </div>
          {result.abstained && (
            <p role="status" style={{ fontSize: 13, color: 'var(--yellow)' }}>
              The reader was not confident enough to decide, so this prescription needs a manual check.
            </p>
          )}
          <div>
            <h2 style={{ fontSize: 14, fontWeight: 600, marginBottom: 4 }}>Reasons</h2>
            <ul data-testid="rx-reasons" style={{ fontSize: 13, paddingLeft: 18 }}>
              {result.reasons.map(r => <li key={r}>{r}</li>)}
            </ul>
          </div>
          <table aria-label="Fields read" style={{ fontSize: 13, borderCollapse: 'collapse' }}>
            <thead>
              <tr><th style={{ textAlign: 'left', padding: '4px 8px' }}>Field</th>
                <th style={{ textAlign: 'left', padding: '4px 8px' }}>Value</th></tr>
            </thead>
            <tbody>
              {FIELD_ORDER.filter(f => f in result.fields).map(f => (
                <tr key={f}>
                  <td style={{ padding: '4px 8px', color: 'var(--tx3)' }}>{f.replace(/_/g, ' ')}</td>
                  <td style={{ padding: '4px 8px' }}>{result.fields[f] ?? <em>not read</em>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      <p data-testid="rx-disclaimer" style={{ fontSize: 12, color: 'var(--tx3)', lineHeight: 1.5 }}>
        Synthetic prescriptions only. The dose limits are illustrative, not clinical guidance, and the result is a
        decision aid: a pharmacist or physician checks every prescription. Images are not stored.
      </p>
    </div>
  );
}
