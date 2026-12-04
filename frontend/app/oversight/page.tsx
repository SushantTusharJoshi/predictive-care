'use client';
import { useEffect, useId, useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import { Hidden } from '../../components/admin/Deidentified';
import { ReliancePanel } from '../../components/admin/ReliancePanel';
import {
  Alert, Badge, Button, Card, Cluster, DataTable, Field, PageContainer, PageHeader, Skeleton, Stack, Textarea,
  type Column,
} from '../../components/ui';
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
const day = (s?: string | null) => (s ? String(s).slice(0, 10) : '');

function FlagAction({ row, onFlagged }: { row: Row; onFlagged: (msg: string) => void }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const errorId = useId();
  if (row.flagged_for_review) return <Badge tone="warning" icon="flag">Flagged</Badge>;
  if (!open) {
    return (
      <Button icon="flag" onClick={() => setOpen(true)}>Flag for physician review</Button>
    );
  }
  const send = async () => {
    if (note.trim().length < MIN_NOTE) { setError(`Write at least ${MIN_NOTE} characters for the physician.`); return; }
    setBusy(true);
    try {
      await api(`/oversight/${row.recommendation_id}/flag`, { method: 'POST', body: JSON.stringify({ reason: note.trim() }) });
      onFlagged(`Flagged ${row.mrn} for physician review.`);
    } catch {
      setError('The flag was not sent. Try again.');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div role="group" aria-label={`Flag ${row.mrn} for physician review`} className="ui-stack ui-anim-enter">
      <Field label="Note for the physician" hint={`Required, at least ${MIN_NOTE} characters. The physician sees this note.`}>
        <Textarea rows={2} value={note} onChange={e => setNote(e.target.value)} aria-required
          aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined} />
      </Field>
      {error && <p id={errorId} role="alert" className="ui-field__error">Error: {error}</p>}
      <Cluster gap={2}>
        <Button variant="primary" onClick={send} loading={busy} loadingText="Sending...">Send flag</Button>
        <Button onClick={() => { setOpen(false); setError(''); }}>Cancel</Button>
      </Cluster>
    </div>
  );
}

const nameColumn = <T,>(): Column<T> => ({ key: 'name', header: 'Name', render: () => <Hidden /> });

export default function OversightPage() {
  const [mounted, setMounted] = useState(false);
  const [data, setData] = useState<Oversight | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [message, setMessage] = useState('');
  const [denied, setDenied] = useState(false);
  const router = useRouter();

  const load = async () => {
    setLoading(true);
    try { setData(await api('/oversight')); setFailed(false); } catch { setFailed(true); }
    setLoading(false);
  };

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (getRole() !== 'admin') { setDenied(true); return; }
    load();
  }, []);

  const flagged = (msg: string) => { setMessage(msg); load(); };

  if (!mounted) return null;
  if (denied) return <DeniedPage />;
  const d = data;
  // a demo admin may look but not flag: the action is left out, not shown disabled
  const canFlag = !!d?.can_flag;
  const action = (): Column<Row>[] => (canFlag
    ? [{ key: 'flag', header: 'Physician review', minWidth: 240, render: r => <FlagAction row={r} onFlagged={flagged} /> }]
    : [{ key: 'flag', header: 'Physician review', render: r => (r.flagged_for_review ? <Badge tone="warning" icon="flag">Flagged</Badge> : 'Not flagged') }]);

  const score = (r: Row) => `${pct(r.predicted_probability)} / ${pct(r.threshold)}`;
  const againstColumns: Column<Row>[] = [
    { key: 'mrn', header: 'MRN', minWidth: 140, rowHeader: true },
    nameColumn<Row>(),
    { key: 'prediction', header: 'Prediction', minWidth: 140, render: r => label(r.prediction_type) },
    { key: 'score', header: 'Score / threshold', numeric: true, minWidth: 140, render: score },
    { key: 'visit', header: 'Visit', render: r => label(r.visit_type) },
    { key: 'status', header: 'Decision', render: r => <span className="ui-capitalize">{r.status}</span> },
    { key: 'reason', header: 'Reason category', minWidth: 160, render: r => label(r.reason_category) || 'Not recorded' },
    { key: 'decided', header: 'Decided by', minWidth: 140,
      render: r => (<>{r.decided_by}{r.decided_at && <div className="ui-text-muted ui-text-sm ui-tabular">{day(r.decided_at)}</div>}</>) },
    ...action(),
  ];
  const overdueColumns: Column<Row>[] = [
    { key: 'mrn', header: 'MRN', minWidth: 140, rowHeader: true },
    nameColumn<Row>(),
    { key: 'prediction', header: 'Prediction', minWidth: 140, render: r => label(r.prediction_type) },
    { key: 'score', header: 'Score / threshold', numeric: true, minWidth: 140, render: score },
    { key: 'visit', header: 'Visit', render: r => label(r.visit_type) },
    { key: 'days', header: 'Days pending', numeric: true, render: r => (r.days_pending == null ? '' : String(r.days_pending)) },
    ...action(),
  ];
  const flagColumns: Column<FlagRow>[] = [
    { key: 'mrn', header: 'MRN', minWidth: 140, rowHeader: true },
    nameColumn<FlagRow>(),
    { key: 'prediction', header: 'Prediction', minWidth: 140, render: f => label(f.prediction_type) },
    { key: 'status', header: 'Status', render: f => <span className="ui-capitalize">{f.recommendation_status}</span> },
    { key: 'by', header: 'Flagged by' },
    { key: 'note', header: 'Note', minWidth: 220, render: f => f.reason },
    { key: 'created', header: 'Flagged on', numeric: true, render: f => day(f.created_at) },
  ];
  const flagRows = (d?.flags ?? []).map(f => ({ ...f, by: f.flagged_by }));

  let body: ReactNode;
  if (failed && !d) {
    body = (
      <Alert tone="danger" title="Could not load oversight"
        action={<Button icon="refresh" onClick={load}>Try again</Button>}>
        The oversight lists are not available right now.
      </Alert>
    );
  } else if (loading && !d) {
    body = (
      <Stack gap={6}>
        <Skeleton label="Loading oversight..." height={160} />
        <Skeleton height={160} />
      </Stack>
    );
  } else if (d) {
    body = (
      <Stack gap={6}>
        <Card title={`Caregiver decisions against the model (${d.against_model.length})`}
          description="Rejected or modified while the model scored the patient at or above its threshold.">
          <DataTable caption="Rejected or modified recommendations" captionHidden columns={againstColumns}
            rows={d.against_model} rowKey={r => r.recommendation_id} maxHeight={null}
            emptyTitle="No decisions against the model"
            emptyDescription="No recommendation at or above the threshold was rejected or modified." />
        </Card>
        <Card title={`High-risk recommendations pending more than ${d.overdue_days} days (${d.overdue.length})`}
          description="At or above the threshold and still waiting for a care-team decision.">
          <DataTable caption="Overdue high-risk recommendations" captionHidden columns={overdueColumns}
            rows={d.overdue} rowKey={r => r.recommendation_id} maxHeight={null}
            emptyTitle="Nothing overdue"
            emptyDescription={`No high-risk recommendation has waited more than ${d.overdue_days} days.`} />
        </Card>
        <Card title={`Open flags (${d.flags.length})`} description="Flags waiting for the patient's physician to look again.">
          <DataTable caption="Flags waiting for a physician" captionHidden columns={flagColumns}
            rows={flagRows} rowKey={f => String(f.flag_id)} maxHeight={null}
            emptyTitle="No open flags" emptyDescription="Flags you send appear here until a physician resolves them." />
        </Card>
        <ReliancePanel />
      </Stack>
    );
  }

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Oversight"
          description="Follow-up decisions by MRN and reason category. You cannot approve or reject; a flag asks the patient's physician to look again." />
        <Stack gap={6}>
          {message && <Alert tone="success" title={message} />}
          {d && !canFlag && (
            <Alert tone="info" role={null} title="Flagging is turned off for this account">
              You can review these lists. A configured administrator account sends flags.
            </Alert>
          )}
          {body}
        </Stack>
      </PageContainer>
    </div>
  );
}
