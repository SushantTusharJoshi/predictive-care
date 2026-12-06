'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { api, isForbidden } from '../../lib/api';
import { formatPercent, isLiveTarget, topRisk } from '../../lib/risk';
import { can, type Me } from '../../lib/roles';
import { Alert, Badge, Button, ButtonLink, Cluster, DataTable, EmptyState, RiskBadge, Skeleton, Stack, type Column } from '../ui';
import { sentence, targetLabel } from '../clinical/format';
import '../clinical/clinical.css';
import { FORBIDDEN_TEXT, Notice, Section } from './PortalPage';
import CareTeamConfirmations from './CareTeamConfirmations';

type RiskCell = { state: 'loading' } | { state: 'failed'; forbidden: boolean } | { state: 'ok'; info: any; target: string | null };

// Nurse and physician home: the caller's care-team patients (the server limits GET /patients to the care team).
// The list route returns model risk to the admin only, so a physician loads one patient's risk on request from
// GET /patients/{id}, which carries predictions for roles with view_predictions. Nurses get no risk column.
export default function CareTeamHome({ me }: { me: Me }) {
  const [rows, setRows] = useState<any[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState('');
  const [forbidden, setForbidden] = useState(false);
  const [risk, setRisk] = useState<Record<string, RiskCell>>({});
  const showRisk = can(me, 'view_predictions');

  function load() {
    setError('');
    setRows(null);
    api('/patients?page_size=100&sort_by=last_name&sort_dir=asc')
      .then(r => { setRows(r.patients || []); setTotal(r.total || 0); })
      .catch(err => {
        setForbidden(isForbidden(err));
        setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Your patient list is not available right now.');
      });
  }

  useEffect(load, []);

  async function loadRisk(id: string) {
    setRisk(r => ({ ...r, [id]: { state: 'loading' } }));
    try {
      const detail = await api(`/patients/${encodeURIComponent(id)}`);
      const preds = detail.predictions || {};
      const scores: Record<string, number> = {};
      Object.entries(preds).forEach(([k, v]: [string, any]) => {
        if (isLiveTarget(k) && v && typeof v === 'object' && Number.isFinite(Number(v.probability))) {
          scores[k] = Number(v.probability);
        }
      });
      const top = topRisk(scores);
      setRisk(r => ({ ...r, [id]: { state: 'ok', info: top ? preds[top.target] : preds, target: top?.target ?? null } }));
    } catch (err) {
      setRisk(r => ({ ...r, [id]: { state: 'failed', forbidden: isForbidden(err) } }));
    }
  }

  function riskCell(p: any) {
    const name = [p.first_name, p.last_name].filter(Boolean).join(' ') || 'this patient';
    const cell = risk[p.patient_id];
    if (!cell) {
      return <Button aria-label={`Show top risk for ${name}`} onClick={() => loadRisk(p.patient_id)}>Show</Button>;
    }
    if (cell.state === 'loading') return <span className="ui-text-muted">Loading</span>;
    if (cell.state === 'failed') {
      if (cell.forbidden) return <span className="ui-text-muted">Not available</span>;
      return <Button icon="refresh" aria-label={`Try again: top risk for ${name}`} onClick={() => loadRisk(p.patient_id)}>Try again</Button>;
    }
    // no score: only this patient lacks the data the models need
    if (!cell.target) return <RiskBadge level={null} />;
    const t = cell.info;
    // an uncalibrated score only orders patients, so it is shown as a percentile, not a percent
    if (t.calibrated === false) {
      return <Badge tone="neutral" icon="info">Percentile {t.percentile ?? '-'}, {targetLabel(cell.target)}</Badge>;
    }
    return <RiskBadge level={t.risk_level} value={`${formatPercent(t.probability)}, ${targetLabel(cell.target)}`} />;
  }

  const columns: Column<any>[] = [
    { key: 'name', header: 'Name', rowHeader: true, minWidth: 160, render: p => (
      <Link className="cl-row-link" href={`/patient/${p.patient_id}`}>
        {[p.first_name, p.last_name].filter(Boolean).join(' ') || 'Open record'}
      </Link>
    ) },
    { key: 'age', header: 'Age', numeric: true, minWidth: 96, render: p => (p.age != null ? `${p.age} years` : '-') },
    { key: 'adherence', header: 'Adherence group', render: p => sentence(p.adherence_archetype) || '-' },
    ...(showRisk ? [{ key: 'risk', header: 'Top model risk', render: riskCell }] : []),
  ];

  return (
    <Stack gap={6}>
      <Cluster>
        <ButtonLink href="/approvals" variant="primary">Open the Approvals queue</ButtonLink>
        {can(me, 'view_clinical') && <ButtonLink href="/dashboard/patients" icon="search">Search my patients</ButtonLink>}
      </Cluster>
      <Section title={`My care team${rows ? ` (${total} ${total === 1 ? 'patient' : 'patients'})` : ''}`}>
        {error ? (
          forbidden ? <Notice text={error} /> : (
            <Alert tone="danger" title={error} action={<Button icon="refresh" onClick={load}>Try again</Button>}>
              Check your connection, then try again.
            </Alert>
          )
        ) : !rows ? (
          <Skeleton label="Loading your patients" lines={5} height={44} />
        ) : rows.length === 0 ? (
          <EmptyState title="No patients on your care team yet."
            description="Patients appear here once a physician or admin adds you to their care team." />
        ) : (
          <DataTable caption="Patients on my care team, by last name" captionHidden rows={rows}
            rowKey={p => p.patient_id || p.mrn} columns={columns} emptyTitle="" maxHeight={null} />
        )}
      </Section>
      {/* "Care team confirmations" (security L-9). Below the list on purpose: it appears only after its request
          answers and is usually empty, so above the list it pushed the page down on load (layout shift 0.28). */}
      <CareTeamConfirmations me={me} />
    </Stack>
  );
}
