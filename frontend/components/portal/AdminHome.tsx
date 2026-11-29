'use client';
import { useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { formatPercent, isUncalibrated, topRisk } from '../../lib/risk';
import { can, type Me } from '../../lib/roles';
import { Hidden } from '../admin/Deidentified';
import { ButtonLink, Card, Cluster, DataTable, Skeleton, Stack, Stat, StatGroup, type Column } from '../ui';
import { FORBIDDEN_TEXT, Notice, pretty } from './PortalPage';

// Admin home, de-identified: counts from GET /stats and risk by MRN from GET /patients (the server already
// strips names and ids for the admin). As a second guard this screen copies only the MRN and the risk fields
// out of each row, so a name can never render here even if a response carried one.
export type AdminRow = { mrn: string; risk_scores: Record<string, number> | null; risk_calibrated: Record<string, boolean | null> | null };

export function deidentify(rows: any[]): AdminRow[] {
  return (rows || []).map(r => ({
    mrn: String(r?.mrn ?? ''), risk_scores: r?.risk_scores ?? null, risk_calibrated: r?.risk_calibrated ?? null,
  }));
}

const BUCKETS = [
  { label: 'Under 20%', min: 0, max: 0.2 },
  { label: '20 to 40%', min: 0.2, max: 0.4 },
  { label: '40 to 60%', min: 0.4, max: 0.6 },
  { label: '60 to 80%', min: 0.6, max: 0.8 },
  { label: '80% and over', min: 0.8, max: 1.01 },
];

export default function AdminHome({ me }: { me: Me }) {
  const [stats, setStats] = useState<any>(null);
  const [rows, setRows] = useState<AdminRow[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api('/stats').then(setStats).catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Counts are not available right now.'));
    api('/patients?page_size=200&sort_by=age&sort_dir=desc')
      .then(r => setRows(deidentify(r.patients)))
      .catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Risk data is not available right now.'));
  }, []);

  const count = (key: string, label?: string) =>
    (stats ? stats[key] : error ? null : <Skeleton width="4ch" height={36} label={label} />);
  const targets = Array.from(new Set((rows || []).flatMap(r => Object.keys(r.risk_scores || {})))).sort();
  const ranked = (rows || [])
    .map(r => ({ ...r, top: topRisk(r.risk_scores) }))
    .filter(r => r.top)
    .sort((a, b) => b.top!.prob - a.top!.prob)
    .slice(0, 10);

  type Bucketed = { target: string; uncal: boolean; counts: number[] };
  const distribution: Bucketed[] = targets.map(t => ({
    target: t,
    uncal: (rows || []).some(r => isUncalibrated(r.risk_calibrated, t)),
    counts: BUCKETS.map(b => (rows || []).filter(r => {
      const v = r.risk_scores?.[t];
      return v != null && v >= b.min && v < b.max;
    }).length),
  }));
  const distColumns: Column<Bucketed>[] = [
    { key: 'target', header: 'Target', minWidth: 180, rowHeader: true,
      render: d => (<><span className="ui-capitalize">{pretty(d.target)}</span>
        {d.uncal && <div className="ui-text-muted ui-text-sm">Uncalibrated: orders patients only</div>}</>) },
    ...BUCKETS.map((b, i) => ({ key: b.label, header: b.label, numeric: true, render: (d: Bucketed) => d.counts[i] })),
  ];
  type Ranked = (typeof ranked)[number];
  const rankColumns: Column<Ranked>[] = [
    { key: 'mrn', header: 'MRN', minWidth: 140, rowHeader: true },
    { key: 'name', header: 'Name', render: () => <Hidden /> },
    { key: 'target', header: 'Target', minWidth: 140, render: r => <span className="ui-capitalize">{pretty(r.top!.target)}</span> },
    { key: 'score', header: 'Score', numeric: true,
      render: r => (isUncalibrated(r.risk_calibrated, r.top!.target) ? 'Uncalibrated' : formatPercent(r.top!.prob)) },
  ];

  return (
    <Stack gap={6}>
      <Cluster gap={3}>
        {can(me, 'view_oversight') && <ButtonLink href="/oversight" variant="primary" icon="flag">Oversight</ButtonLink>}
        {can(me, 'view_audit') && <ButtonLink href="/admin?tab=audit" icon="file">Audit log</ButtonLink>}
        {can(me, 'invite_staff') && <ButtonLink href="/admin/invites" icon="mail">Staff invitations</ButtonLink>}
      </Cluster>
      {error && <Notice text={error} />}

      {/* the tiles keep their size while the counts load, so nothing below them moves */}
      <StatGroup label="System counts">
        <Stat label="Patients" value={count('total_patients', 'Loading counts...')} detail="All records" />
        <Stat label="Average age" value={count('avg_age')} detail="Years" />
        <Stat label="ER visits" value={count('er_visits_30d')} detail="Last 30 days" />
        <Stat label="Pending approvals" value={count('pending_recommendations')} detail="Waiting for a clinician" />
      </StatGroup>

      <Card title={`Risk distribution${rows ? ` (${rows.length} patients, MRN only)` : ''}`}
        description="Patients per model score band, for each prediction target.">
        {!rows && !error && <Skeleton label="Loading risk..." lines={4} height={44} />}
        {rows && targets.length === 0 && <p className="ui-text-muted">No model scores yet: the models are not loaded.</p>}
        {targets.length > 0 && (
          <Stack gap={6}>
            <DataTable caption="Patients per score band" columns={distColumns} rows={distribution}
              rowKey={d => d.target} maxHeight={null} emptyTitle="No model scores" />
            {ranked.length > 0 && (
              <DataTable caption="Highest risk" columns={rankColumns} rows={ranked} rowKey={r => r.mrn}
                maxHeight={null} emptyTitle="No scored patients" data-testid="admin-risk-table" />
            )}
          </Stack>
        )}
      </Card>

      {stats?.by_archetype && (
        <Card title="Adherence groups" description="Patients per adherence archetype.">
          <StatGroup label="Patients per adherence group">
            {Object.entries(stats.by_archetype).map(([k, v]: [string, any]) => (
              <Stat key={k} label={<span className="ui-capitalize">{k}</span>} value={v} />
            ))}
          </StatGroup>
        </Card>
      )}
    </Stack>
  );
}
