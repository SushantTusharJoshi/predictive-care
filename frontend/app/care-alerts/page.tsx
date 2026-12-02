'use client';
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import {
  Alert, Badge, Button, Checkbox, DataTable, PageContainer, PageHeader, Skeleton, type Column, type Tone,
} from '../../components/ui';
import { api, isForbidden } from '../../lib/api';
import { isDemoUsername } from '../../lib/roles';
import { loadMe } from '../../lib/session';
import { describe, type CareAlert } from '../../lib/careAlerts';
import UnverifiedDoses from '../../components/clinical/UnverifiedDoses';

// Care-team alerts (backend/app/routers/care_alerts.py): each role sees the alerts routed to it for patients on its
// care team (low risk changes to the coordinator, moderate and ER risk at the model's threshold to the nurse, high
// risk above 0.7 to the physician, missed-dose outreach to the nurse); the admin sees every alert by MRN. The server decides what
// each role sees; this page only shows it. Alerts inform: acknowledging one only marks it seen.

type Response = { alerts: CareAlert[]; role: string; deidentified: boolean };

const TITLE = 'Care-team alerts';
const TONE: Record<string, Tone> = { high: 'danger', moderate: 'warning', low: 'info' };
const LEAD: Record<string, string> = {
  physician: 'High risk alerts for your patients (a score above 70%), marked immediate.',
  nurse: 'Moderate risk alerts, ER-visit scores at the model\'s threshold, and missed-dose outreach for your patients.',
  coordinator: 'Patients whose risk dropped to low, for follow-up planning.',
  admin: 'Every alert, by MRN only.',
};

export default function CareAlertsPage() {
  const router = useRouter();
  const [data, setData] = useState<Response | null>(null);
  const [error, setError] = useState(false);
  const [denied, setDenied] = useState(false);
  const [showSeen, setShowSeen] = useState(false);
  const [busy, setBusy] = useState<number | null>(null);
  const [notice, setNotice] = useState('');
  // the shared demo logins cannot mark alerts seen (the server refuses too), so they get no button
  const [canAck, setCanAck] = useState(false);

  const load = useCallback((seen: boolean) => {
    setError(false);
    api(`/care-alerts?include_acknowledged=${seen}`).then(setData).catch(err => {
      if (isForbidden(err)) setDenied(true); else setError(true);
    });
  }, []);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    load(showSeen);
  }, [load, showSeen]);

  useEffect(() => {
    if (!localStorage.getItem('token')) return;
    loadMe().then(me => setCanAck(!isDemoUsername(me.username)
      && (me.permissions || []).includes('acknowledge_alerts'))).catch(() => setCanAck(false));
  }, []);

  async function acknowledge(id: number) {
    setBusy(id);
    setNotice('');
    try {
      await api(`/care-alerts/${id}/acknowledge`, { method: 'POST' });
      setNotice('Marked as seen.');
      load(showSeen);
    } catch {
      setNotice('Could not mark it as seen. It may have been seen already. Refresh and try again.');
    }
    setBusy(null);
  }

  if (denied) return <DeniedPage />;
  const admin = !!data?.deidentified;

  const columns: Column<CareAlert>[] = [
    { key: 'severity', header: 'Severity', rowHeader: true, minWidth: 140, render: a => (
      <span><Badge tone={TONE[a.severity] || 'neutral'}>{a.immediate ? 'High: immediate' : a.severity}</Badge></span>) },
    { key: 'patient', header: 'Patient', minWidth: 160, render: a => (admin || !a.patient_id
      ? <span className="ui-tabular ui-nowrap">{a.mrn || 'Hidden'}</span>
      : <Link href={`/patient/${a.patient_id}`} className="ui-cell-link">{a.name || a.mrn || 'Patient'}</Link>) },
    { key: 'what', header: 'What happened', minWidth: 260, render: a => describe(a) },
    ...(admin ? [{ key: 'role', header: 'Routed to', render: (a: CareAlert) => a.route_role }] : []),
    { key: 'when', header: 'Raised', render: a => (a.created_at ? new Date(a.created_at).toLocaleString() : '-') },
    ...(admin || !canAck ? [] : [{ key: 'action', header: 'Action', render: (a: CareAlert) => (a.acknowledged
      ? <span>Seen</span>
      : <Button variant="secondary" onClick={() => acknowledge(a.id)} loading={busy === a.id}
        loadingText="Saving...">Mark as seen</Button>) }]),
  ];

  let body: ReactNode;
  if (error) {
    body = <Alert tone="danger" title="Error: the alerts did not load"
      action={<Button icon="refresh" onClick={() => load(showSeen)}>Try again</Button>}>
      Check your connection and try again. Nothing was changed.
    </Alert>;
  } else if (!data) {
    body = <Skeleton label="Loading alerts..." lines={4} height={52} />;
  } else {
    body = (
      <>
        <Checkbox label="Show alerts already marked as seen" checked={showSeen}
          onChange={e => setShowSeen(e.target.checked)} />
        {notice && <p role="status">{notice}</p>}
        <DataTable caption="Care-team alerts, immediate first" captionHidden columns={columns} rows={data.alerts}
          rowKey={a => String(a.id)} emptyTitle="No alerts for you right now"
          emptyDescription="New alerts appear here when a patient's risk level changes or doses are missed." />
      </>
    );
  }

  return (
    <>
      <Nav />
      <PageContainer>
        <PageHeader title={TITLE}
          description={`${LEAD[data?.role || ''] || 'Alerts routed to you by severity.'} Alerts inform; you decide what to do.`} />
        {body}
        {!admin && <UnverifiedDoses />}
      </PageContainer>
    </>
  );
}
