'use client';
import { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import {
  Alert, Button, ButtonLink, DataTable, EmptyState, PageContainer, PageHeader, Skeleton, Stack, Stat, StatGroup,
} from '../../components/ui';
import { formatTime, num, sentence, targetLabel } from '../../components/clinical/format';
import '../../components/clinical/clinical.css';
import { api } from '../../lib/api';
import { RoleGate } from '../../components/RoleDenied';

function DashboardPage() {
  const [mounted, setMounted] = useState(false);
  const [stats, setStats] = useState<any>(null);
  const [failed, setFailed] = useState(false);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const router = useRouter();

  function load() {
    setFailed(false);
    setStats(null);
    api('/stats').then(s => { setStats(s); setLoadedAt(new Date()); }).catch(() => setFailed(true));
  }

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    load();
  }, []);

  if (!mounted) return null;

  const groups = Object.entries(stats?.by_archetype || {}) as [string, number][];
  const grouped = groups.reduce((a, [, n]) => a + Number(n || 0), 0);
  const metrics = Object.entries(stats?.model_metrics || {}) as [string, any][];

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Dashboard"
          description={loadedAt ? `Counts across all patients in PredictiveCare. Loaded at ${formatTime(loadedAt)}.`
            : 'Counts across all patients in PredictiveCare.'} />

        {failed ? (
          <Alert tone="danger" title="The dashboard figures could not be loaded."
            action={<Button icon="refresh" onClick={load}>Try again</Button>}>
            Check your connection, then try again.
          </Alert>
        ) : !stats ? (
          <Stack gap={6}>
            <Skeleton label="Loading the dashboard" height={112} />
            <Skeleton lines={6} height={24} />
          </Stack>
        ) : !stats.total_patients ? (
          <EmptyState title="No patients in the system yet."
            description="Figures appear here once patient records are loaded."
            action={<ButtonLink href="/dashboard/patients" icon="search">Open patient search</ButtonLink>} />
        ) : (
          <Stack gap={8}>
            <StatGroup label="Key figures">
              <Stat label="Patients" value={num(stats.total_patients)} />
              <Stat label="Average age" value={stats.avg_age != null ? `${num(stats.avg_age, 1)} years` : null} />
              <Stat label="ER visits, last 30 days" value={num(stats.er_visits_30d)} />
              {stats.pending_recommendations != null && (
                <Stat label="Follow-ups waiting for approval" value={num(stats.pending_recommendations)} />
              )}
            </StatGroup>

            <DataTable caption="Patients by adherence group" rows={groups} rowKey={([g]) => g} maxHeight={null}
              emptyTitle="No adherence groups recorded yet." columns={[
                { key: 'group', header: 'Adherence group', rowHeader: true, render: ([g]) => sentence(g) },
                { key: 'count', header: 'Patients', numeric: true, render: ([, n]) => num(n) },
                { key: 'share', header: 'Share', numeric: true,
                  render: ([, n]) => (grouped ? `${num((Number(n) / grouped) * 100, 1)}%` : '-') },
              ]} />

            {stats.model_metrics && (
              <DataTable caption="Model performance: area under the ROC curve (AUC, 0.5 is chance, 1.0 is perfect), from the last training run"
                rows={metrics} rowKey={([m]) => m} maxHeight={null} emptyTitle="No model metrics yet." columns={[
                  { key: 'model', header: 'Model', rowHeader: true, render: ([m]) => targetLabel(m) },
                  { key: 'auc', header: 'AUC', numeric: true, render: ([, info]) => num(info?.auc, 3) },
                ]} />
            )}
          </Stack>
        )}
      </PageContainer>
    </div>
  );
}

// Who may open this page is set in ROUTE_ACCESS (lib/roles.ts): other roles get the shared denied state first.
export default function GuardedPage() {
  return <RoleGate route="/dashboard"><DashboardPage /></RoleGate>;
}
