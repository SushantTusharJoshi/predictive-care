'use client';
import { useState, useEffect, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Link from 'next/link';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import {
  Alert, Button, ButtonLink, Card, DataTable, Field, FilterBar, PageContainer, PageHeader, RiskBadge, Select,
  Skeleton, Stack, type Column,
} from '../../components/ui';
import { api, getRole } from '../../lib/api';
import { formatPercent, isUncalibrated, rankLabel, rankOf } from '../../lib/risk';

// Risk alerts: every model score above 0.4 on the patient list, highest first, on the app's one risk scale
// (above 0.7 high, else moderate). An uncalibrated score only orders patients, so it shows as a rank. A row
// without a name shows "Hidden" rather than a blank; a list that carries no risk scores (the physician's today)
// shows the empty state.

type AlertRow = {
  key: string; patient_id?: string; mrn?: string; target: string; uncalibrated: boolean; name: string | null;
  age?: number; archetype?: string; model: string; probability: number; risk_level: 'high' | 'moderate';
  display?: string;
};

const LEVELS = [
  { value: 'all', label: 'All alerts' },
  { value: 'high', label: 'High risk only' },
  { value: 'moderate', label: 'Moderate risk only' },
] as const;
const MODEL_TEXT: Record<string, string> = {
  er_visit_30d: 'ER visit, 30 days', care_need_30d: 'Care need, 30 days', care_need_90d: 'Care need, 90 days',
};
const HIDDEN = 'Hidden';
// the roles the nav links here (lib/roles.ts: view_alerts and view_clinical, not de-identified); any other role is
// shown the shared "not available for your role" state before the patient list is fetched
const ALERT_ROLES = ['physician', 'nurse'];

export default function AlertsPage() {
  const [mounted, setMounted] = useState(false);
  const [alerts, setAlerts] = useState<AlertRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState<'all' | 'high' | 'moderate'>('all');
  const [denied, setDenied] = useState(false);
  const router = useRouter();

  useEffect(() => {
    document.title = 'Risk alerts - PredictiveCare';
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (!ALERT_ROLES.includes(getRole())) { setDenied(true); return; }
    fetchAlerts();
  }, []);

  const fetchAlerts = async () => {
    setLoading(true);
    setError('');
    try {
      // Get high-risk patients
      const res = await api('/patients?page_size=50&sort_by=last_name&sort_dir=asc');
      const patients = res.patients || [];

      const alertList: AlertRow[] = [];
      patients.forEach((p: any) => {
        if (!p.risk_scores) return;
        Object.entries(p.risk_scores).forEach(([model, score]: [string, any]) => {
          const prob = Number(score);
          if (prob > 0.4) {
            alertList.push({
              key: `${p.patient_id || p.mrn}-${model}`,
              patient_id: p.patient_id,
              mrn: p.mrn,
              target: model,
              uncalibrated: isUncalibrated(p.risk_calibrated, model),
              name: p.first_name || p.last_name ? `${p.first_name ?? ''} ${p.last_name ?? ''}`.trim() : null,
              age: p.age,
              archetype: p.adherence_archetype,
              model: model.replace(/_/g, ' '),
              probability: prob,
              risk_level: prob > 0.7 ? 'high' : 'moderate',
            });
          }
        });
      });

      alertList.sort((a, b) => b.probability - a.probability);
      // Uncalibrated scores only order patients: label them by rank within their target.
      const byTarget: Record<string, number[]> = {};
      patients.forEach((p: any) => Object.entries(p.risk_scores || {}).forEach(([t, v]) => {
        if (Number.isFinite(Number(v))) (byTarget[t] ||= []).push(Number(v));
      }));
      alertList.forEach(a => {
        const all = byTarget[a.target] || [];
        a.display = a.uncalibrated ? rankLabel(rankOf(a.probability, all), all.length) : formatPercent(a.probability);
      });
      setAlerts(alertList);
    } catch {
      setError('The patient list could not be loaded, so no alerts can be shown. Check your connection and try again.');
    }
    setLoading(false);
  };

  if (!mounted) return null;
  if (denied) return <DeniedPage />;

  const filtered = filter === 'all' ? alerts : alerts.filter(a => a.risk_level === filter);
  const high = alerts.filter(a => a.risk_level === 'high').length;

  const columns: Column<AlertRow>[] = [
    { key: 'patient', header: 'Patient', minWidth: 160, rowHeader: true,
      render: a => (a.name && a.patient_id
        ? <Link href={`/patient/${a.patient_id}`} className="ui-cell-link">{a.name}</Link>
        : <span>{a.name || HIDDEN}</span>) },
    { key: 'mrn', header: 'MRN', render: a => <span className="ui-tabular ui-nowrap">{a.mrn || HIDDEN}</span> },
    { key: 'age', header: 'Age (years)', numeric: true, render: a => (a.age ?? '-') },
    { key: 'adherence', header: 'Adherence pattern', render: a => <span className="ui-capitalize">{a.archetype || '-'}</span> },
    { key: 'model', header: 'Prediction', render: a => MODEL_TEXT[a.target] || a.model },
    { key: 'risk', header: 'Risk', minWidth: 200,
      render: a => <RiskBadge level={a.risk_level} value={a.display} /> },
  ];

  let body: ReactNode;
  if (error) {
    body = (
      <Alert tone="danger" title="Error: the alerts did not load"
        action={<Button icon="refresh" onClick={fetchAlerts}>Try again</Button>}>{error}</Alert>
    );
  } else if (loading) {
    body = <Skeleton label="Loading alerts..." lines={5} height={52} />;
  } else {
    body = (
      <DataTable caption="Risk alerts, highest score first" captionHidden columns={columns} rows={filtered}
        rowKey={a => a.key}
        emptyTitle={alerts.length ? 'No alerts at this risk level' : 'No risk alerts to show'}
        emptyDescription={alerts.length
          ? 'Choose "All alerts" to see every patient above the alert line.'
          : (
            <>
              Patients with a model score above 40% show here. Your patient list carries no risk scores right now;
              open a patient to see their predictions.{' '}
              <ButtonLink href="/dashboard/patients" icon="users">Open the patient list</ButtonLink>
            </>
          )} />
    );
  }

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Risk alerts"
          description={loading || error ? 'Patients whose model score is above 40% on any prediction.'
            : `${filtered.length} alert${filtered.length === 1 ? '' : 's'} shown, ${high} high risk. Scores above 70% are high risk, 40% to 70% moderate.`} />
        <Card>
          <Stack gap={5}>
            <FilterBar label="Filter alerts">
              <Field label="Risk level">
                <Select value={filter} onChange={e => setFilter(e.target.value as typeof filter)}>
                  {LEVELS.map(l => <option key={l.value} value={l.value}>{l.label}</option>)}
                </Select>
              </Field>
            </FilterBar>
            {body}
          </Stack>
        </Card>
      </PageContainer>
    </div>
  );
}
