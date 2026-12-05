'use client';
import { useState, useEffect, useCallback, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import {
  Alert, Badge, Button, Card, Checkbox, ConfirmDialog, DataTable, Field, FilterBar, Input, PageContainer,
  PageHeader, RiskBadge, Select, Skeleton, Stack, Textarea, type Column, type Tone,
} from '../../components/ui';
import { api, getRole } from '../../lib/api';
import { cardOpened, decisionSent, decisionTiming } from '../../lib/reliance';

// PC-F5: the approval queue. Nothing is booked until a physician or nurse on the patient's care team approves.
// Physicians and nurses see the model risk and decide; approve asks once with the patient and visit named, reject
// and modify need a reason category and text. Physicians also see the admin's review flags, marked on the row.
// The coordinator sees no clinical columns, cannot decide, and books approved visits. The admin never reads the
// queue (the server refuses it) and works from the Oversight page, where the only action is "Flag for physician
// review" with a reason; this page sends the admin there.

type Flag = { flag_id: number; reason: string; flagged_at: string };
type Item = {
  recommendation_id: string; patient_id?: string; mrn?: string; patient_name?: string;
  prediction_type?: string; predicted_probability?: number; risk_band?: string | null; threshold?: number;
  visit_type: string; window_start: string; window_end: string; status: string; created_at: string;
  specialty?: string | null;   // FR-3.3.2, from the diagnoses; absent for roles that do not see diagnoses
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
// the queue's bands on the app's one risk scale (RiskBadge): medium reads as moderate
const RISK_LEVEL: Record<string, string> = { high: 'high', medium: 'moderate', low: 'low' };
const PREDICTION_TEXT: Record<string, string> = {
  er_visit_30d: 'ER visit, 30 days', care_need_30d: 'Care need, 30 days', care_need_90d: 'Care need, 90 days',
};
const STATUS_TONE: Record<string, { tone: Tone; icon?: 'clock' | 'x' | 'edit' }> = {
  pending: { tone: 'neutral', icon: 'clock' }, approved: { tone: 'success' }, modified: { tone: 'info', icon: 'edit' },
  rejected: { tone: 'neutral', icon: 'x' },
};

const label = (s?: string | null) => (s ? String(s).replace(/_/g, ' ') : '');
const sentence = (s?: string | null) => { const t = label(s); return t ? t[0].toUpperCase() + t.slice(1) : ''; };
const who = (r: Item) => r.patient_name || r.mrn || 'this patient';

function DecisionForm({ item, action, categories, onDone, onCancel }: {
  item: Item; action: 'rejected' | 'modified'; categories: string[];
  onDone: (msg: string) => void; onCancel: () => void;
}) {
  const [category, setCategory] = useState('');
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const ready = !!category && reason.trim().length >= MIN_REASON;
  const verb = action === 'rejected' ? 'Reject' : 'Modify';

  const submit = async () => {
    if (!ready) { setError(`Choose a reason category and write at least ${MIN_REASON} characters.`); return; }
    setBusy(true);
    try {
      await api(`/approvals/${item.recommendation_id}/decision`, {
        method: 'POST', body: JSON.stringify({ action, reason_category: category, reason: reason.trim(),
          ...decisionTiming(item.patient_id) }),
      });
      decisionSent(item.patient_id);
      onDone(action === 'rejected' ? `Rejected the ${label(item.visit_type)} visit for ${who(item)}`
        : `Modified the ${label(item.visit_type)} visit for ${who(item)}`);
    } catch { setError('The decision was refused. Nothing was changed; check the reason and try again.'); }
    setBusy(false);
  };

  return (
    <div role="group" aria-label={`${verb} recommendation for ${who(item)}`} className="ui-decision ui-anim-enter">
      <p className="ui-decision__title">
        {verb} the {label(item.visit_type)} visit for {who(item)}
      </p>
      <Field label="Reason category">
        <Select value={category} onChange={e => setCategory(e.target.value)}>
          <option value="">Choose a category</option>
          {categories.map(c => <option key={c} value={c}>{sentence(c)}</option>)}
        </Select>
      </Field>
      <Field label="Reason" hint={`At least ${MIN_REASON} characters. Seen by the care team, not by oversight.`}>
        <Textarea value={reason} onChange={e => setReason(e.target.value)} rows={2} />
      </Field>
      {error && <Alert tone="danger">{error}</Alert>}
      <div className="ui-cluster">
        <Button variant="primary" onClick={submit} loading={busy} loadingText="Saving">Confirm {verb.toLowerCase()}</Button>
        <Button variant="ghost" onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

export default function ApprovalsPage() {
  const [mounted, setMounted] = useState(false);
  const [queue, setQueue] = useState<Queue | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [filters, setFilters] = useState({ status: 'pending', visit_type: '', prediction_type: '', risk_band: '', flagged: false });
  const [open, setOpen] = useState<{ id: string; action: 'rejected' | 'modified' } | null>(null);
  const [approving, setApproving] = useState<Item | null>(null);
  const [busy, setBusy] = useState(false);
  const [dates, setDates] = useState<Record<string, string>>({});
  const [denied, setDenied] = useState<'admin' | 'other' | null>(null);
  const router = useRouter();

  const load = useCallback(async (f: typeof filters) => {
    setLoading(true);
    setLoadError('');
    const qs = new URLSearchParams({ status: f.status });
    if (f.visit_type) qs.set('visit_type', f.visit_type);
    if (f.prediction_type) qs.set('prediction_type', f.prediction_type);
    if (f.risk_band) qs.set('risk_band', f.risk_band);
    if (f.flagged) qs.set('flagged', 'true');
    try {
      const q: Queue = await api(`/approvals/queue?${qs}`);
      // research seed (reliance): a row on screen starts its decision clock (lib/reliance.ts)
      if (q?.can_decide) q.items?.forEach(i => cardOpened(i.patient_id));
      setQueue(q);
    } catch { setLoadError('The approval queue could not be loaded. Check your connection and try again.'); }
    setLoading(false);
  }, []);

  useEffect(() => {
    document.title = 'Approval queue - PredictiveCare';
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    const role = getRole();
    if (role === 'admin') { setDenied('admin'); return; }
    if (!QUEUE_ROLES.includes(role)) { setDenied('other'); return; }
    load(filters);
  }, []);

  const setFilter = (key: keyof typeof filters, value: string | boolean) => {
    const next = { ...filters, [key]: value };
    setFilters(next);
    load(next);
  };

  const done = (msg: string) => {
    setOpen(null);
    setActionError('');
    setNotice(msg);
    load(filters);
  };

  const approve = async () => {
    if (!approving) return;
    setActionError('');
    setNotice('');
    setBusy(true);
    try {
      await api(`/approvals/${approving.recommendation_id}/decision`, { method: 'POST',
        body: JSON.stringify({ action: 'approved', ...decisionTiming(approving.patient_id) }) });
      decisionSent(approving.patient_id);
      const item = approving;
      setApproving(null);
      done(`Approved the ${label(item.visit_type)} visit for ${who(item)}`);
    } catch {
      setApproving(null);
      setActionError('The approval was refused. Nothing was booked. Reload the queue to see its current state.');
    }
    setBusy(false);
  };

  const markReviewed = async (item: Item) => {
    if (!item.flag) return;
    try {
      await api(`/approvals/flags/${item.flag.flag_id}/resolve`, { method: 'POST' });
      done(`Flag on ${who(item)} marked reviewed`);
    } catch { setActionError('The flag could not be marked reviewed. Try again.'); }
  };

  const schedule = async (item: Item) => {
    const when = dates[item.recommendation_id];
    if (!when) { setActionError(`Choose a visit date for ${who(item)} first.`); return; }
    try {
      await api(`/schedule/${item.recommendation_id}/visit-date`, { method: 'POST', body: JSON.stringify({ visit_date: when }) });
      done(`Visit for ${who(item)} scheduled for ${when}`);
    } catch { setActionError('Scheduling was refused. Nothing was booked; check the date and try again.'); }
  };

  if (!mounted) return null;
  if (denied === 'admin') return <DeniedPage alternative={{ href: '/oversight', label: 'Review follow-up decisions in Oversight' }} />;
  if (denied) return <DeniedPage />;
  const q = queue;
  const clinical = !!q?.clinical;

  const patientCol: Column<Item> = {
    key: 'patient', header: 'Patient', minWidth: 180, rowHeader: true,
    render: r => (
      <Stack gap={1}>
        {r.patient_id ? <Link href={`/patient/${r.patient_id}`} className="ui-cell-link">{r.patient_name}</Link> : <span>{r.patient_name}</span>}
        {r.mrn && <span className="ui-text-secondary ui-text-sm ui-tabular ui-nowrap">MRN {r.mrn}</span>}
        {r.flag && (
          <span className="ui-flag-note">
            <Badge tone="warning" icon="flag">Flagged</Badge>
            <span>Flagged for review: {r.flag.reason}</span>
          </span>
        )}
      </Stack>
    ),
  };
  const actionsCol: Column<Item> = {
    key: 'actions', header: <span className="sr-only">Actions</span>, minWidth: 220,
    render: r => {
      const decidable = !!q?.can_decide && (r.status === 'pending' || !!r.flag);
      const schedulable = !!q?.can_schedule && (r.status === 'approved' || r.status === 'modified');
      const parts: ReactNode[] = [];
      if (decidable) {
        parts.push(
          <div key="decide" className="ui-cluster ui-row-actions">
            <Button variant="primary" onClick={() => { setOpen(null); setApproving(r); }}>Approve</Button>
            <Button onClick={() => setOpen({ id: r.recommendation_id, action: 'modified' })}>Modify</Button>
            <Button onClick={() => setOpen({ id: r.recommendation_id, action: 'rejected' })}>Reject</Button>
          </div>,
        );
      }
      if (r.flag && q?.can_decide) {
        parts.push(<Button key="reviewed" variant="ghost" icon="check" onClick={() => markReviewed(r)}>Mark reviewed</Button>);
      }
      if (open?.id === r.recommendation_id && q) {
        parts.push(<DecisionForm key="form" item={r} action={open.action} categories={q.reason_categories}
          onDone={done} onCancel={() => setOpen(null)} />);
      }
      if (schedulable) {
        parts.push(
          <div key="schedule" className="ui-cluster ui-row-actions">
            <Input type="date" aria-label={`Visit date for ${who(r)}`} value={dates[r.recommendation_id] || ''}
              onChange={e => setDates(d => ({ ...d, [r.recommendation_id]: e.target.value }))} />
            <Button variant="primary" onClick={() => schedule(r)}>{r.scheduled_for ? 'Reschedule' : 'Schedule'}</Button>
          </div>,
        );
      }
      return parts.length ? <Stack gap={2}>{parts}</Stack> : <span className="ui-text-muted">No action</span>;
    },
  };
  const statusCol: Column<Item> = {
    key: 'status', header: 'Status',
    render: r => {
      const s = STATUS_TONE[r.status] || { tone: 'neutral' as Tone };
      return (
        <Stack gap={1}>
          <Badge tone={s.tone} icon={s.icon ?? true}>{sentence(r.status)}</Badge>
          {r.decided_by && <span className="ui-text-muted ui-text-sm">by {r.decided_by}</span>}
        </Stack>
      );
    },
  };
  const visitCol: Column<Item> = {
    key: 'visit', header: 'Visit and window', minWidth: 160,
    render: r => (
      <Stack gap={1}>
        <span>{sentence(r.visit_type)}</span>
        {r.specialty && <span className="ui-text-secondary ui-text-sm">Specialty: {sentence(r.specialty)}</span>}
        <span className="ui-text-secondary ui-text-sm ui-tabular ui-nowrap">{r.window_start} to {r.window_end}</span>
      </Stack>
    ),
  };

  const columns: Column<Item>[] = clinical
    ? [patientCol,
      { key: 'risk', header: 'Risk', minWidth: 170,
        render: r => (
          <Stack gap={1}>
            <RiskBadge level={r.risk_band ? RISK_LEVEL[r.risk_band] : null}
              value={r.predicted_probability != null ? `${(Number(r.predicted_probability) * 100).toFixed(1)}%` : undefined} />
            <span className="ui-text-secondary ui-text-sm">{PREDICTION_TEXT[r.prediction_type || ''] || sentence(r.prediction_type)}</span>
          </Stack>
        ) },
      visitCol, statusCol,
      { key: 'reason', header: 'Reason', minWidth: 160,
        render: r => (
          <Stack gap={1}>
            {r.reason_category && <span>{label(r.reason_category)}</span>}
            {r.reason && <span className="ui-text-secondary ui-text-sm">{r.reason}</span>}
          </Stack>
        ) },
      actionsCol]
    : [patientCol, visitCol, statusCol,
      { key: 'category', header: 'Reason category', render: r => <span>{label(r.reason_category)}</span> },
      { key: 'booked', header: 'Booked', render: r => (r.scheduled_for ? `${r.scheduled_for} (${r.scheduled_by})` : 'Not yet') },
      actionsCol];

  // at most two banners: what the viewer just did (or why it failed), then the oversight flags, then the demo note
  const banners = [
    notice && !actionError && <Alert key="done" tone="success">{notice}.</Alert>,
    actionError && <Alert key="err" tone="danger" title="Error: the action did not go through">{actionError}</Alert>,
    q?.flags_visible && q.flagged_count > 0 && (
      <Alert key="flags" tone="warning" title="Oversight asked you to look again">
        {q.flagged_count} recommendation{q.flagged_count === 1 ? '' : 's'} flagged for your review by oversight. Flagged
        rows are listed first.
      </Alert>
    ),
    q && !q.can_decide && clinical && (
      <Alert key="demo" tone="info" role={null}>
        Demo account: you can view the queue, but deciding needs a real clinician account.
      </Alert>
    ),
  ].filter(Boolean).slice(0, 2);

  let body: ReactNode;
  if (loadError && !q) {
    body = (
      <Alert tone="danger" title="Error: the queue did not load"
        action={<Button icon="refresh" onClick={() => load(filters)}>Try again</Button>}>{loadError}</Alert>
    );
  } else if (loading && !q) {
    body = <Skeleton label="Loading the approval queue..." lines={5} height={56} />;
  } else {
    body = (
      <DataTable caption="Recommendations in the approval queue" captionHidden columns={columns} rows={q?.items || []}
        rowKey={r => r.recommendation_id} rowData={r => ({ 'data-flagged': r.flag ? 'true' : undefined })}
        emptyTitle="No recommendations match these filters"
        emptyDescription="Follow-ups suggested for patients on your care team show here. Change the status filter to see decided ones." />
    );
  }

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Approval queue"
          description={clinical || !q
            ? 'Model-suggested follow-ups for patients on your care team. Nothing is booked until a clinician approves; reject and modify need a reason.'
            : 'Follow-ups for patients on your care team. Clinicians decide; you book the approved visits.'} />
        <Card>
            <Stack gap={5}>
              <FilterBar label="Filter the queue">
                <Field label="Status">
                  <Select value={filters.status} onChange={e => setFilter('status', e.target.value)}>
                    {STATUSES.map(s => <option key={s} value={s}>{sentence(s)}</option>)}
                  </Select>
                </Field>
                <Field label="Visit type">
                  <Select value={filters.visit_type} onChange={e => setFilter('visit_type', e.target.value)}>
                    <option value="">All</option>
                    {(q?.visit_types || []).map(v => <option key={v} value={v}>{sentence(v)}</option>)}
                  </Select>
                </Field>
                {clinical && (
                  <Field label="Prediction type">
                    <Select value={filters.prediction_type} onChange={e => setFilter('prediction_type', e.target.value)}>
                      <option value="">All</option>
                      {PREDICTION_TYPES.map(p => <option key={p} value={p}>{PREDICTION_TEXT[p]}</option>)}
                    </Select>
                  </Field>
                )}
                {clinical && (
                  <Field label="Risk band">
                    <Select value={filters.risk_band} onChange={e => setFilter('risk_band', e.target.value)}>
                      <option value="">All</option>
                      {RISK_BANDS.map(b => <option key={b} value={b}>{sentence(RISK_LEVEL[b])} risk</option>)}
                    </Select>
                  </Field>
                )}
                {q?.flags_visible && (
                  <Checkbox label="Flagged for my review only" checked={filters.flagged}
                    onChange={e => setFilter('flagged', e.target.checked)} />
                )}
              </FilterBar>
              {/* below the filters, so a banner that arrives with the data does not push the filters down */}
              {banners.length > 0 && <Stack gap={3}>{banners}</Stack>}
              {body}
            </Stack>
        </Card>
      </PageContainer>
      <ConfirmDialog open={!!approving} tone="primary" title="Approve this follow-up?"
        message={approving ? (
          <>
            {sentence(approving.visit_type)} visit for {who(approving)}
            {approving.mrn ? ` (MRN ${approving.mrn})` : ''}, between {approving.window_start} and {approving.window_end}.
            Once approved, the coordinator can book it.
          </>
        ) : ''}
        confirmLabel={approving ? `Approve visit for ${who(approving)}` : 'Approve visit'} loading={busy}
        onConfirm={approve} onCancel={() => setApproving(null)} />
    </div>
  );
}
