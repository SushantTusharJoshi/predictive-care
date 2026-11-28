'use client';
import { useState, useEffect, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { api, getRole } from '../../lib/api';

// PC-F5: admin oversight of follow-up approvals. The admin never approves or rejects. Rows are de-identified
// (MRN only) and show the clinician's reason category, never the free text. A flag asks the patient's
// physician to look again; it changes nothing about the recommendation.

type Row = {
  recommendation_id: string; mrn: string | null; prediction_type: string; predicted_probability: number | null;
  threshold: number; visit_type: string; status: string; decided_by?: string | null; decided_at?: string | null;
  reason_category?: string | null; created_at?: string | null; days_pending?: number | null; flagged_for_review: boolean;
};
type FlagRow = {
  flag_id: number; recommendation_id: string; mrn: string | null; prediction_type: string;
  recommendation_status: string; flagged_by: string; reason: string; created_at: string;
};
type Oversight = { against_model: Row[]; overdue: Row[]; flags: FlagRow[]; overdue_days: number; can_flag: boolean };

const MIN_NOTE = 5;
const label = (s?: string | null) => (s ? String(s).replace(/_/g, ' ') : '');
const pct = (p?: number | null) => (p == null ? '' : `${(Number(p) * 100).toFixed(1)}%`);
const cell = { padding: '8px 12px', verticalAlign: 'top' as const };
const small = { fontSize: 12, padding: '4px 10px' };

function Table({ headers, children }: { headers: string[]; children: ReactNode }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
        <thead>
          <tr style={{ borderBottom: '1px solid var(--border)' }}>
            {headers.map((h, i) => (
              <th key={h || i} scope="col" style={{ padding: '8px 12px', textAlign: 'left', color: 'var(--tx3)', fontSize: 12, fontWeight: 600 }}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

function FlagAction({ row, canFlag, onFlagged }: { row: Row; canFlag: boolean; onFlagged: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  if (row.flagged_for_review) return <span style={{ fontSize: 12, color: 'var(--orange)' }}>Flagged</span>;
  if (!open) {
    return (
      <button className="btn btn-secondary" style={{ ...small, opacity: canFlag ? 1 : 0.5 }} disabled={!canFlag}
        onClick={() => setOpen(true)}>Flag for physician review</button>
    );
  }
  const send = async () => {
    if (note.trim().length < MIN_NOTE) { setError(`Write at least ${MIN_NOTE} characters for the physician.`); return; }
    try {
      await api(`/oversight/${row.recommendation_id}/flag`, { method: 'POST', body: JSON.stringify({ reason: note.trim() }) });
      onFlagged(`Flagged ${row.mrn} for physician review.`);
    } catch { setError('The flag was refused.'); }
  };
  return (
    <div role="group" aria-label={`Flag ${row.mrn} for physician review`} style={{ display: 'grid', gap: 6, minWidth: 240 }}>
      <textarea aria-label="Note for the physician" rows={2} value={note} onChange={e => setNote(e.target.value)} />
      {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>{error}</div>}
      <div>
        <button className="btn btn-primary" style={{ ...small, marginRight: 6 }} onClick={send}>Send flag</button>
        <button className="btn btn-secondary" style={small} onClick={() => setOpen(false)}>Cancel</button>
      </div>
    </div>
  );
}

export default function OversightPage() {
  const [mounted, setMounted] = useState(false);
  const [data, setData] = useState<Oversight | null>(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState('');
  const router = useRouter();

  const load = async () => {
    setLoading(true);
    try { setData(await api('/oversight')); } catch { setMessage('Could not load oversight.'); }
    setLoading(false);
  };

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (getRole() !== 'admin') { router.push('/dashboard'); return; }
    load();
  }, []);

  const flagged = (msg: string) => { setMessage(msg); load(); };

  if (!mounted) return null;
  const d = data;

  return (
    <div>
      <Nav />
      <main style={{ padding: 24, maxWidth: 1300, margin: '0 auto' }}>
        <h1 style={{ fontSize: 24, fontWeight: 700, marginBottom: 8 }}>Oversight</h1>
        <p style={{ color: 'var(--tx3)', fontSize: 14, marginBottom: 16 }}>
          De-identified view of follow-up decisions: patients appear by MRN only and reasons by category.
          You cannot approve or reject; a flag asks the patient&apos;s physician to look again.
        </p>
        {message && <div className="card" role="status" style={{ marginBottom: 16, fontSize: 14 }}>{message}</div>}
        {loading && !d ? (
          <div style={{ padding: 40, textAlign: 'center', color: 'var(--tx3)' }}>Loading...</div>
        ) : !d ? null : (
          <>
            <section aria-labelledby="against-model" className="card" style={{ marginBottom: 16 }}>
              <h2 id="against-model" style={{ fontSize: 18, fontWeight: 600, marginBottom: 8 }}>
                Caregiver decisions against the model ({d.against_model.length})
              </h2>
              <p style={{ color: 'var(--tx3)', fontSize: 13, marginBottom: 8 }}>
                Rejected or modified while the model scored the patient at or above its threshold.
              </p>
              {d.against_model.length === 0 ? <div style={{ color: 'var(--tx3)' }}>None.</div> : (
                <Table headers={['MRN', 'Prediction', 'Score / threshold', 'Visit', 'Decision', 'Reason category', 'Decided', '']}>
                  {d.against_model.map(r => (
                    <tr key={r.recommendation_id} style={{ borderBottom: '1px solid var(--border)' }}>
                      <td style={cell}>{r.mrn}</td>
                      <td style={cell}>{label(r.prediction_type)}</td>
                      <td style={cell}>{pct(r.predicted_probability)} / {pct(r.threshold)}</td>
                      <td style={cell}>{label(r.visit_type)}</td>
                      <td style={cell}>{r.status}</td>
                      <td style={cell}>{label(r.reason_category) || 'not recorded'}</td>
                      <td style={cell}>{r.decided_by}{r.decided_at && <div style={{ fontSize: 12, color: 'var(--tx3)' }}>{String(r.decided_at).slice(0, 10)}</div>}</td>
                      <td style={cell}><FlagAction row={r} canFlag={d.can_flag} onFlagged={flagged} /></td>
                    </tr>
                  ))}
                </Table>
              )}
            </section>

            <section aria-labelledby="overdue" className="card" style={{ marginBottom: 16 }}>
              <h2 id="overdue" style={{ fontSize: 18, fontWeight: 600, marginBottom: 8 }}>
                High-risk recommendations pending more than {d.overdue_days} days ({d.overdue.length})
              </h2>
              {d.overdue.length === 0 ? <div style={{ color: 'var(--tx3)' }}>None.</div> : (
                <Table headers={['MRN', 'Prediction', 'Score / threshold', 'Visit', 'Days pending', '']}>
                  {d.overdue.map(r => (
                    <tr key={r.recommendation_id} style={{ borderBottom: '1px solid var(--border)' }}>
                      <td style={cell}>{r.mrn}</td>
                      <td style={cell}>{label(r.prediction_type)}</td>
                      <td style={cell}>{pct(r.predicted_probability)} / {pct(r.threshold)}</td>
                      <td style={cell}>{label(r.visit_type)}</td>
                      <td style={cell}>{r.days_pending}</td>
                      <td style={cell}><FlagAction row={r} canFlag={d.can_flag} onFlagged={flagged} /></td>
                    </tr>
                  ))}
                </Table>
              )}
            </section>

            <section aria-labelledby="open-flags" className="card">
              <h2 id="open-flags" style={{ fontSize: 18, fontWeight: 600, marginBottom: 8 }}>
                Open flags ({d.flags.length})
              </h2>
              {d.flags.length === 0 ? <div style={{ color: 'var(--tx3)' }}>No open flags.</div> : (
                <Table headers={['MRN', 'Prediction', 'Status', 'Flagged by', 'Note', 'Flagged']}>
                  {d.flags.map(f => (
                    <tr key={f.flag_id} style={{ borderBottom: '1px solid var(--border)' }}>
                      <td style={cell}>{f.mrn}</td>
                      <td style={cell}>{label(f.prediction_type)}</td>
                      <td style={cell}>{f.recommendation_status}</td>
                      <td style={cell}>{f.flagged_by}</td>
                      <td style={cell}>{f.reason}</td>
                      <td style={cell}>{String(f.created_at).slice(0, 10)}</td>
                    </tr>
                  ))}
                </Table>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
