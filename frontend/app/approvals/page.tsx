'use client';
import { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { api, getRole } from '../../lib/api';

// PC-F5: the approval queue. Nothing is booked until a physician or nurse on the patient's care team approves.
// Physicians and nurses see the model risk and decide; reject and modify need a reason category and text.
// Physicians also see the admin's review flags, highlighted. The coordinator sees no clinical columns,
// cannot decide, and books approved visits. The admin works from the Oversight page instead.

type Flag = { flag_id: number; reason: string; flagged_at: string };
type Item = {
  recommendation_id: string; patient_id?: string; mrn?: string; patient_name?: string;
  prediction_type?: string; predicted_probability?: number; risk_band?: string | null; threshold?: number;
  visit_type: string; window_start: string; window_end: string; status: string; created_at: string;
  decided_by?: string | null; decided_at?: string | null; reason_category?: string | null; reason?: string | null;
  scheduled_for?: string | null; scheduled_by?: string | null; flag?: Flag | null;
};
type Queue = {
  items: Item[]; clinical: boolean; can_decide: boolean; can_schedule: boolean; flags_visible: boolean;
  flagged_count: number; reason_categories: string[]; visit_types: string[];
};

const QUEUE_ROLES = ['physician', 'nurse', 'coordinator'];
const STATUSES = ['pending', 'approved', 'modified', 'rejected', 'decided', 'all'];
const PREDICTION_TYPES = ['er_visit_30d', 'care_need_30d', 'care_need_90d'];
const RISK_BANDS = ['high', 'medium', 'low'];
const MIN_REASON = 5;
const BAND_COLOR: Record<string, string> = { high: 'var(--red)', medium: 'var(--yellow)', low: 'var(--green)' };

const label = (s?: string | null) => (s ? String(s).replace(/_/g, ' ') : '');
const cell = { padding: '8px 12px', verticalAlign: 'top' as const };
const small = { fontSize: 12, padding: '4px 10px' };

function DecisionForm({ item, action, categories, onDone, onCancel }: {
  item: Item; action: 'rejected' | 'modified'; categories: string[];
  onDone: (msg: string) => void; onCancel: () => void;
}) {
  const [category, setCategory] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const ready = !!category && reason.trim().length >= MIN_REASON;
  const verb = action === 'rejected' ? 'Reject' : 'Modify';

  const submit = async () => {
    if (!ready) { setError(`Pick a reason category and write at least ${MIN_REASON} characters.`); return; }
    try {
      await api(`/approvals/${item.recommendation_id}/decision`, {
        method: 'POST', body: JSON.stringify({ action, reason_category: category, reason: reason.trim() }),
      });
      onDone(`Recommendation ${action}.`);
    } catch { setError('The decision was refused.'); }
  };

  return (
    <div role="group" aria-label={`${verb} recommendation for ${item.patient_name || item.mrn}`}
      style={{ display: 'grid', gap: 6, marginTop: 8, minWidth: 260 }}>
      <label style={{ fontSize: 12 }}>
        Reason category
        <select aria-label="Reason category" value={category} onChange={e => setCategory(e.target.value)}
          style={{ display: 'block', width: '100%' }}>
          <option value="">Choose...</option>
          {categories.map(c => <option key={c} value={c}>{label(c)}</option>)}
        </select>
      </label>
      <label style={{ fontSize: 12 }}>
        Reason
        <textarea aria-label="Reason" value={reason} onChange={e => setReason(e.target.value)} rows={2}
          style={{ display: 'block', width: '100%' }} />
      </label>
      {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 12 }}>{error}</div>}
      <div>
        <button className="btn btn-primary" style={{ ...small, marginRight: 6 }} onClick={submit}>Confirm {verb.toLowerCase()}</button>
        <button className="btn btn-secondary" style={small} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export default function ApprovalsPage() {
  const [mounted, setMounted] = useState(false);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [loading, setLoading] = useState(true);
  const [message, setMessage] = useState('');
  const [filters, setFilters] = useState({ status: 'pending', visit_type: '', prediction_type: '', risk_band: '', flagged: false });
  const [open, setOpen] = useState<{ id: string; action: 'rejected' | 'modified' } | null>(null);
  const [dates, setDates] = useState<Record<string, string>>({});
  const router = useRouter();

  const load = useCallback(async (f: typeof filters) => {
    setLoading(true);
    const qs = new URLSearchParams({ status: f.status });
    if (f.visit_type) qs.set('visit_type', f.visit_type);
    if (f.prediction_type) qs.set('prediction_type', f.prediction_type);
    if (f.risk_band) qs.set('risk_band', f.risk_band);
    if (f.flagged) qs.set('flagged', 'true');
    try {
      setQueue(await api(`/approvals/queue?${qs}`));
    } catch { setMessage('Could not load the approval queue.'); }
    setLoading(false);
  }, []);

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    const role = getRole();
    if (role === 'admin') { router.push('/oversight'); return; }
    if (!QUEUE_ROLES.includes(role)) { router.push('/dashboard'); return; }
    load(filters);
  }, []);

  const setFilter = (key: keyof typeof filters, value: string | boolean) => {
    const next = { ...filters, [key]: value };
    setFilters(next);
    load(next);
  };

  const done = (msg: string) => { setOpen(null); setMessage(msg); load(filters); };

  const approve = async (item: Item) => {
    setMessage('');
    try {
      await api(`/approvals/${item.recommendation_id}/decision`, { method: 'POST', body: JSON.stringify({ action: 'approved' }) });
      done('Recommendation approved.');
    } catch { setMessage('The decision was refused.'); }
  };

  const markReviewed = async (item: Item) => {
    if (!item.flag) return;
    try {
      await api(`/approvals/flags/${item.flag.flag_id}/resolve`, { method: 'POST' });
      done('Flag marked reviewed.');
    } catch { setMessage('Could not mark the flag reviewed.'); }
  };

  const schedule = async (item: Item) => {
    const when = dates[item.recommendation_id];
    if (!when) { setMessage('Pick a date to schedule the visit.'); return; }
    try {
      await api(`/schedule/${item.recommendation_id}/visit-date`, { method: 'POST', body: JSON.stringify({ visit_date: when }) });
      done(`Visit scheduled for ${when}.`);
    } catch { setMessage('Scheduling was refused.'); }
  };

  if (!mounted) return null;
  const q = queue;
  const clinical = !!q?.clinical;
  const headers = clinical
    ? ['Patient', 'MRN', 'Prediction', 'Risk', 'Visit', 'Window', 'Status', 'Reason', '']
    : ['Patient', 'MRN', 'Visit', 'Window', 'Status', 'Reason category', 'Booked', ''];

  return (
    <div>
      <Nav />
      <main style={{ padding: 24, maxWidth: 1300, margin: '0 auto' }}>
        <h1 style={{ fontSize: 24, fontWeight: 700, marginBottom: 8 }}>Approval queue</h1>
        <p style={{ color: 'var(--tx3)', fontSize: 14, marginBottom: 16 }}>
          {clinical || !q
            ? 'Model-suggested follow-ups for patients on your care team. Nothing is booked until a clinician approves; reject and modify need a reason.'
            : 'Follow-ups for patients on your care team. Clinicians decide; you book the approved visits.'}
        </p>

        <div className="card" style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginBottom: 16, alignItems: 'end' }}>
          <label style={{ fontSize: 12 }}>Status
            <select aria-label="Status" value={filters.status} onChange={e => setFilter('status', e.target.value)} style={{ display: 'block' }}>
              {STATUSES.map(s => <option key={s} value={s}>{label(s)}</option>)}
            </select>
          </label>
          <label style={{ fontSize: 12 }}>Visit type
            <select aria-label="Visit type" value={filters.visit_type} onChange={e => setFilter('visit_type', e.target.value)} style={{ display: 'block' }}>
              <option value="">All</option>
              {(q?.visit_types || []).map(v => <option key={v} value={v}>{label(v)}</option>)}
            </select>
          </label>
          {clinical && (
            <>
              <label style={{ fontSize: 12 }}>Prediction type
                <select aria-label="Prediction type" value={filters.prediction_type} onChange={e => setFilter('prediction_type', e.target.value)} style={{ display: 'block' }}>
                  <option value="">All</option>
                  {PREDICTION_TYPES.map(p => <option key={p} value={p}>{label(p)}</option>)}
                </select>
              </label>
              <label style={{ fontSize: 12 }}>Risk band
                <select aria-label="Risk band" value={filters.risk_band} onChange={e => setFilter('risk_band', e.target.value)} style={{ display: 'block' }}>
                  <option value="">All</option>
                  {RISK_BANDS.map(b => <option key={b} value={b}>{b}</option>)}
                </select>
              </label>
            </>
          )}
          {q?.flags_visible && (
            <label style={{ fontSize: 13, display: 'flex', gap: 6, alignItems: 'center' }}>
              <input type="checkbox" checked={filters.flagged} onChange={e => setFilter('flagged', e.target.checked)} />
              Flagged for my review only
            </label>
          )}
        </div>

        {q?.flags_visible && q.flagged_count > 0 && (
          <div className="card" role="status" style={{ marginBottom: 16, borderLeft: '3px solid var(--orange)', fontSize: 14 }}>
            {q.flagged_count} recommendation{q.flagged_count === 1 ? '' : 's'} flagged for your review by oversight.
          </div>
        )}
        {q && !q.can_decide && clinical && (
          <div className="card" style={{ marginBottom: 16, borderLeft: '3px solid var(--accent2)', fontSize: 14 }}>
            Demo account: you can view the queue, but deciding needs a real clinician account.
          </div>
        )}
        {message && <div className="card" role="status" style={{ marginBottom: 16, fontSize: 14 }}>{message}</div>}

        {loading && !q ? (
          <div style={{ padding: 40, textAlign: 'center', color: 'var(--tx3)' }}>Loading...</div>
        ) : !q || q.items.length === 0 ? (
          <div className="card" style={{ color: 'var(--tx3)' }}>No recommendations match these filters.</div>
        ) : (
          <div className="card" style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
              <thead>
                <tr style={{ borderBottom: '1px solid var(--border)' }}>
                  {headers.map((h, i) => (
                    <th key={h || i} scope="col" style={{ padding: '8px 12px', textAlign: 'left', color: 'var(--tx3)', fontSize: 12, fontWeight: 600 }}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {q.items.map(r => {
                  const flagged = !!r.flag;
                  const decidable = q.can_decide && (r.status === 'pending' || flagged);
                  const schedulable = q.can_schedule && (r.status === 'approved' || r.status === 'modified');
                  return (
                    <tr key={r.recommendation_id} data-flagged={flagged ? 'true' : undefined}
                      style={{ borderBottom: '1px solid var(--border)',
                               background: flagged ? 'rgba(249, 115, 22, 0.08)' : undefined,
                               borderLeft: flagged ? '3px solid var(--orange)' : undefined }}>
                      <td style={cell}>
                        {r.patient_id ? <a href={`/patient/${r.patient_id}`} style={{ color: 'var(--accent)' }}>{r.patient_name}</a> : r.patient_name}
                        {flagged && (
                          <div style={{ fontSize: 12, color: 'var(--orange)', marginTop: 4 }}>
                            Flagged for review: {r.flag!.reason}
                          </div>
                        )}
                      </td>
                      <td style={cell}>{r.mrn}</td>
                      {clinical && <td style={cell}>{label(r.prediction_type)}</td>}
                      {clinical && (
                        <td style={cell}>
                          {r.predicted_probability != null && `${(Number(r.predicted_probability) * 100).toFixed(1)}%`}
                          {r.risk_band && <span style={{ marginLeft: 6, fontSize: 12, color: BAND_COLOR[r.risk_band] }}>{r.risk_band}</span>}
                        </td>
                      )}
                      <td style={cell}>{label(r.visit_type)}</td>
                      <td style={cell}>{r.window_start} to {r.window_end}</td>
                      <td style={cell}>{r.status}{r.decided_by ? <div style={{ fontSize: 12, color: 'var(--tx3)' }}>by {r.decided_by}</div> : null}</td>
                      <td style={cell}>
                        {label(r.reason_category)}
                        {clinical && r.reason && <div style={{ fontSize: 12, color: 'var(--tx3)' }}>{r.reason}</div>}
                      </td>
                      {!clinical && <td style={cell}>{r.scheduled_for ? `${r.scheduled_for} (${r.scheduled_by})` : ''}</td>}
                      <td style={{ ...cell, whiteSpace: 'nowrap' }}>
                        {decidable && (
                          <>
                            <button className="btn btn-primary" style={{ ...small, marginRight: 6 }} onClick={() => approve(r)}>Approve</button>
                            <button className="btn btn-secondary" style={{ ...small, marginRight: 6 }}
                              onClick={() => setOpen({ id: r.recommendation_id, action: 'modified' })}>Modify</button>
                            <button className="btn btn-secondary" style={small}
                              onClick={() => setOpen({ id: r.recommendation_id, action: 'rejected' })}>Reject</button>
                          </>
                        )}
                        {flagged && q.can_decide && (
                          <button className="btn btn-secondary" style={{ ...small, marginLeft: 6 }} onClick={() => markReviewed(r)}>Mark reviewed</button>
                        )}
                        {open?.id === r.recommendation_id && (
                          <DecisionForm item={r} action={open.action} categories={q.reason_categories}
                            onDone={done} onCancel={() => setOpen(null)} />
                        )}
                        {schedulable && (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <input type="date" aria-label={`Visit date for ${r.patient_name || r.mrn}`}
                              value={dates[r.recommendation_id] || ''}
                              onChange={e => setDates(d => ({ ...d, [r.recommendation_id]: e.target.value }))} />
                            <button className="btn btn-primary" style={small} onClick={() => schedule(r)}>
                              {r.scheduled_for ? 'Reschedule' : 'Schedule'}
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </main>
    </div>
  );
}
