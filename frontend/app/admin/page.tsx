'use client';
import { useState, useEffect, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import { ParityAudit } from '../../components/admin/ParityAudit';
import {
  Alert, Badge, Button, CHART, Card, Cluster, DataTable, EmptyState, Field, FilterBar, PageContainer, PageHeader, Select,
  Skeleton, Stack, Stat, StatGroup, Tabs, useChartDrawIn, type Column,
} from '../../components/ui';
import { api, getRole, isForbidden } from '../../lib/api';
import { BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid, ResponsiveContainer } from 'recharts';

const TABS = ['bias', 'models', 'audit', 'leads'] as const;
type Tab = (typeof TABS)[number];
const PAGE_SIZE = 50;

// Everything this page keeps in the address: the tab, and the audit log's filters and page. Values are role and
// action names picked from lists, never typed text, so no patient detail can end up in the URL.
type View = { tab: Tab; role: string; action: string; page: number };

function readView(search: string): View {
  const q = new URLSearchParams(search);
  const tab = q.get('tab');
  const page = Number(q.get('page'));
  return {
    tab: TABS.includes(tab as Tab) ? (tab as Tab) : 'bias',
    role: q.get('role') || '',
    action: q.get('action') || '',
    page: Number.isInteger(page) && page > 1 ? page : 1,
  };
}

function viewQuery(v: View): string {
  const q = new URLSearchParams({ tab: v.tab });
  if (v.tab === 'audit') {
    if (v.role) q.set('role', v.role);
    if (v.action) q.set('action', v.action);
    if (v.page > 1) q.set('page', String(v.page));
  }
  if (v.tab === 'leads' && v.page > 1) q.set('page', String(v.page));
  return q.toString();
}

const words = (s?: string | null) => (s ? String(s).replace(/_/g, ' ') : '');

export default function AdminPage() {
  const [mounted, setMounted] = useState(false);
  const [view, setView] = useState<View>({ tab: 'bias', role: '', action: '', page: 1 });
  const [auditLog, setAuditLog] = useState<any[]>([]);
  const [auditState, setAuditState] = useState<'ok' | 'forbidden' | 'error'>('ok');
  const [metrics, setMetrics] = useState<any>(null);
  const [biasData, setBiasData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [denied, setDenied] = useState(false);
  const router = useRouter();

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (getRole() !== 'admin') { setDenied(true); return; }
    // /admin?tab=audit opens the audit log directly (linked from the admin home and the nav)
    setView(readView(window.location.search));
    const onPop = () => setView(readView(window.location.search));
    window.addEventListener('popstate', onPop);
    loadData();
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  function go(next: Partial<View>) {
    const v = { ...view, ...next };
    setView(v);
    router.replace(`/admin?${viewQuery(v)}`, { scroll: false });
  }

  const loadData = async () => {
    setLoading(true);
    try {
      const [auditRes, metricsRes, statsRes] = await Promise.all([
        api('/audit').then(r => { setAuditState('ok'); return r; })
          .catch(err => { setAuditState(isForbidden(err) ? 'forbidden' : 'error'); return []; }),
        api('/models/metrics').catch(() => null),
        api('/stats').catch(() => null),
      ]);
      setAuditLog(Array.isArray(auditRes) ? auditRes : auditRes?.events || []);
      setMetrics(metricsRes);

      // Build bias audit data from stats
      if (statsRes?.bias_audit) {
        setBiasData(statsRes.bias_audit);
      } else if (statsRes?.by_archetype) {
        // Simulate bias audit from available data
        const archetypes = statsRes.by_archetype || {};
        const total = Object.values(archetypes).reduce<number>((s: number, v: any) => s + Number(v), 0);
        const biasRows = Object.entries(archetypes).map(([arch, count]: [string, any]) => ({
          group: arch,
          count: Number(count),
          pct: ((Number(count) / total) * 100).toFixed(1),
        }));
        setBiasData({ archetype_distribution: biasRows, total_patients: total });
      }
    } catch (e) { console.error(e); }
    setLoading(false);
  };

  if (!mounted) return null;
  if (denied) return <DeniedPage />;

  const panel = (content: ReactNode) => (loading
    ? <Stack gap={6}><Skeleton label="Loading..." height={120} /><Skeleton lines={4} height={44} /></Stack>
    : content);

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Admin"
          description="Model fairness and performance, and the audit log of who did what. You review; you never approve or override." />
        <Stack gap={6}>
          <Tabs label="Admin sections" value={view.tab} onChange={id => go({ tab: id as Tab, role: '', action: '', page: 1 })}
            items={[
              { id: 'bias', label: 'Fairness', content: panel(<BiasAuditTab data={biasData} metrics={metrics} />) },
              { id: 'models', label: 'Models', content: panel(<ModelMetricsTab metrics={metrics} />) },
              { id: 'audit', label: 'Audit log', content: panel(
                <AuditLogTab events={auditLog} state={auditState} view={view} onChange={go} onRetry={loadData} />) },
              // fetched only while open, so the other tabs make no call for it
              { id: 'leads', label: 'Demo sign-ins', content: view.tab === 'leads'
                ? <DemoLeadsTab page={view.page} onPage={p => go({ page: p })} /> : null },
            ]} />
        </Stack>
      </PageContainer>
    </div>
  );
}

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? 'n/a' : `${(v * 100).toFixed(1)}%`;
}

type Group = {
  group: string; n: number; positives: number; observed_rate: number | null; mean_predicted: number | null;
  flagged_rate: number | null; recall: number | null; false_positive_rate: number | null; roc_auc: number | null;
  enough_data: boolean;
};

const FAIRNESS_COLUMNS: Column<Group>[] = [
  { key: 'group', header: 'Archetype', minWidth: 120, rowHeader: true, render: g => <span className="ui-capitalize">{g.group}</span> },
  { key: 'n', header: 'Patients', numeric: true },
  { key: 'positives', header: 'Positives', numeric: true },
  { key: 'observed', header: 'Observed', numeric: true, render: g => pct(g.observed_rate) },
  { key: 'mean', header: 'Mean predicted', numeric: true, render: g => pct(g.mean_predicted) },
  { key: 'flagged', header: 'Flagged', numeric: true, render: g => pct(g.flagged_rate) },
  { key: 'recall', header: 'Recall', numeric: true, render: g => pct(g.recall) },
  { key: 'fpr', header: 'False positive rate', numeric: true, minWidth: 120, render: g => pct(g.false_positive_rate) },
  { key: 'auc', header: 'ROC-AUC', numeric: true, render: g => g.roc_auc ?? 'n/a' },
  { key: 'data', header: 'Data', minWidth: 150,
    render: g => (g.enough_data ? 'Enough cases' : <Badge tone="warning">Too few cases</Badge>) },
];

// PC-F7: per-archetype rates on the test slice, from the training run's metrics.json
function FairnessByArchetype({ metrics }: { metrics: any }) {
  const targets = Object.entries(metrics || {}).filter(([, info]: [string, any]) => info?.fairness?.groups);
  if (!targets.length) return null;
  return (
    <Card title="Model error rates by adherence archetype"
      description={`Test slice of synthetic demo data. Groups with fewer than ${(targets[0][1] as any).fairness.min_positives_for_rates} positives or negatives are marked; their rates are too noisy to compare.`}>
      <Stack gap={6}>
        {targets.map(([name, info]: [string, any]) => (
          <DataTable key={name} caption={`${words(name)}, threshold ${info.fairness.threshold}`} columns={FAIRNESS_COLUMNS}
            rows={info.fairness.groups as Group[]} rowKey={g => g.group} maxHeight={null}
            emptyTitle="No groups in this run" />
        ))}
      </Stack>
    </Card>
  );
}

// NFR-4.1.5: the same rates and ROC-AUC by age band, gender and insurance type (plus archetype pairs), with every
// pair of groups whose AUC differs by more than the audit's gap flagged for a bias review. From metrics.json.
type AuditGroup = Group & { auc_stable?: boolean; suppressed?: string };
type AuditPair = { groups: [string, string]; auc: [number, number]; gap: number; flagged: boolean };
type AuditDim = { by: string; groups: AuditGroup[]; pairs: AuditPair[]; flagged: AuditPair[]; too_small: string[] };
type Audit = { max_auc_gap: number; min_cases_for_stable_auc: number; review_needed: boolean; dimensions: Record<string, AuditDim> };

const DIMENSION_LABEL: Record<string, string> = {
  age_band: 'Age band', gender: 'Gender', insurance_type: 'Insurance type', adherence_archetype: 'Adherence archetype',
  race: 'Race', ethnicity: 'Ethnicity',
};

const BIAS_GROUP_COLUMNS: Column<AuditGroup>[] = [
  { key: 'group', header: 'Group', minWidth: 140, rowHeader: true },
  // race and ethnicity groups under 11 patients come with no counts or rates (small-cell suppression)
  { key: 'n', header: 'Patients', numeric: true, render: g => g.suppressed ?? g.n },
  { key: 'positives', header: 'Positives', numeric: true, render: g => (g.suppressed ? '-' : g.positives) },
  { key: 'flagged', header: 'Flagged', numeric: true, render: g => pct(g.flagged_rate) },
  { key: 'recall', header: 'Recall', numeric: true, render: g => pct(g.recall) },
  { key: 'fpr', header: 'False positive rate', numeric: true, minWidth: 120, render: g => pct(g.false_positive_rate) },
  { key: 'auc', header: 'ROC-AUC', numeric: true, render: g => g.roc_auc ?? 'n/a' },
  { key: 'stable', header: 'AUC', minWidth: 150,
    render: g => (g.auc_stable ? 'Stable' : <Badge tone="warning">Too few cases</Badge>) },
];

function DemographicAudit({ metrics }: { metrics: any }) {
  const targets = Object.entries(metrics || {}).filter(([, info]: [string, any]) => info?.bias_audit?.dimensions) as [string, any][];
  if (!targets.length) {
    return (
      <Card title="Model performance by age band, gender, insurance, race and ethnicity">
        <p className="ui-text-secondary">
          Computed on the test slice when a model is trained. The loaded model was trained before this report existed,
          so it shows here after the next training run.
        </p>
      </Card>
    );
  }
  const first: Audit = targets[0][1].bias_audit;
  return (
    <Card title="Model performance by age band, gender, insurance, race and ethnicity"
      description={`Test slice of synthetic demo data. Two groups whose ROC-AUC differs by more than ${first.max_auc_gap} are flagged for a bias review; a group needs ${first.min_cases_for_stable_auc} positives and ${first.min_cases_for_stable_auc} negatives for a stable AUC and is not compared otherwise. Reporting only: the model, its calibration and its threshold do not change.`}>
      <Stack gap={6}>
        {targets.map(([name, info]) => {
          const audit: Audit = info.bias_audit;
          const flagged = Object.values(audit.dimensions).flatMap(d => d.flagged.map(p => ({ ...p, by: d.by })));
          return (
            <Stack key={name} gap={4}>
              <h3 className="ui-capitalize">{words(name)}</h3>
              {flagged.length ? (
                <Alert tone="warning" title={`Bias review: ${flagged.length} pair${flagged.length > 1 ? 's' : ''} above the AUC gap`}>
                  <ul>
                    {flagged.map(p => (
                      <li key={`${p.by}-${p.groups.join('-')}`}>
                        {DIMENSION_LABEL[p.by] || words(p.by)}: {p.groups[0]} ({p.auc[0]}) and {p.groups[1]} ({p.auc[1]}), gap {p.gap}
                      </li>
                    ))}
                  </ul>
                </Alert>
              ) : (
                <p>No pair of groups with a stable AUC differs by more than {audit.max_auc_gap}.</p>
              )}
              {['age_band', 'gender', 'insurance_type', 'race', 'ethnicity'].filter(d => audit.dimensions[d]).map(d => (
                <DataTable key={d} caption={`${words(name)}: ${DIMENSION_LABEL[d]}, threshold ${info.bias_audit.threshold}`}
                  columns={BIAS_GROUP_COLUMNS} rows={audit.dimensions[d].groups} rowKey={g => g.group} maxHeight={null}
                  emptyTitle="No groups in this run" />
              ))}
              <ParityAudit target={name} dimensions={audit.dimensions} />
            </Stack>
          );
        })}
      </Stack>
    </Card>
  );
}

type Share = { group: string; count: number; pct: string; diff: number };

function BiasAuditTab({ data, metrics }: { data: any; metrics: any }) {
  const draw = useChartDrawIn();
  if (!data && !metrics) return <EmptyState title="No fairness data yet" description="It appears once the patient counts and a training run are available." />;
  if (!data) return <Stack gap={6}><FairnessByArchetype metrics={metrics} /><DemographicAudit metrics={metrics} /></Stack>;

  const archDist: any[] = data.archetype_distribution || [];
  const chartData = archDist.map((r: any) => ({ name: r.group, patients: r.count }));
  // an even split across the groups is the reference the difference column compares with
  const even = archDist.length ? 100 / archDist.length : 0;
  const rows: Share[] = archDist.map((r: any) => ({ group: r.group, count: Number(r.count), pct: r.pct, diff: parseFloat(r.pct) - even }));
  const columns: Column<Share>[] = [
    { key: 'group', header: 'Archetype', minWidth: 120, rowHeader: true, render: r => <span className="ui-capitalize">{r.group}</span> },
    { key: 'count', header: 'Patients', numeric: true, render: r => r.count.toLocaleString() },
    { key: 'pct', header: 'Share', numeric: true, render: r => `${r.pct}%` },
    { key: 'diff', header: `Difference from an even split (${even.toFixed(1)}%)`, numeric: true, minWidth: 180,
      render: r => `${r.diff > 0 ? '+' : ''}${r.diff.toFixed(1)} points` },
  ];

  return (
    <Stack gap={6}>
      <Card title="Fairness overview">
        <p className="ui-text-secondary">
          How the {data.total_patients?.toLocaleString()} patients spread across adherence archetypes. A large
          imbalance can point to bias in data collection, model predictions or care delivery.
        </p>
      </Card>

      <FairnessByArchetype metrics={metrics} />

      <DemographicAudit metrics={metrics} />

      {chartData.length > 0 && (
        <Card title="Patients per adherence archetype" description="Number of patients. The table below has the same figures.">
          <div role="img" aria-label="Bar chart of patients per adherence archetype; the figures are in the table below.">
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={chartData} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART.grid} vertical={false} />
                <XAxis dataKey="name" tick={CHART.tick} stroke={CHART.axis} />
                <YAxis tick={CHART.tick} stroke={CHART.axis} allowDecimals={false} />
                <Tooltip {...CHART.tooltip} />
                <Bar dataKey="patients" fill={CHART.series[0]} name="Patients" radius={[4, 4, 0, 0]} {...draw} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      )}

      <Card title="Breakdown">
        <DataTable caption="Patients and share per adherence archetype" captionHidden columns={columns} rows={rows}
          rowKey={r => r.group} maxHeight={null} emptyTitle="No archetype counts" />
      </Card>
    </Stack>
  );
}

const fixed = (v: any) => (typeof v === 'number' ? v.toFixed(4) : null);

function ModelMetricsTab({ metrics }: { metrics: any }) {
  const entries = Object.entries(metrics || {});
  if (!metrics || !entries.length) {
    return <EmptyState title="No model metrics yet" description="They appear after the models are trained and loaded." />;
  }
  type Feature = { name: string; importance: string | null };
  const featureColumns: Column<Feature>[] = [
    { key: 'name', header: 'Feature', minWidth: 160, rowHeader: true },
    { key: 'importance', header: 'Importance', numeric: true, render: f => f.importance ?? '-' },
  ];

  return (
    <Stack gap={6}>
      {entries.map(([name, info]: [string, any]) => {
        const features: Feature[] = (info.feature_importances || []).slice(0, 5).map((f: any) => ({
          name: words(f.feature || f[0]), importance: fixed(f.importance ?? f[1]),
        }));
        return (
          <Card key={name} title={<span className="ui-capitalize">{words(name)}</span>} description="Held-out test set of the latest training run.">
            <Stack gap={6}>
              <StatGroup label={`${words(name)} metrics`}>
                <Stat label="AUC-ROC" value={fixed(info.auc)} />
                <Stat label="F1 score" value={fixed(info.f1)} />
                <Stat label="Precision" value={fixed(info.precision)} />
                <Stat label="Recall" value={fixed(info.recall)} />
              </StatGroup>
              {features.length > 0 && (
                <DataTable caption="Top features" columns={featureColumns} rows={features} rowKey={f => f.name}
                  maxHeight={null} emptyTitle="No feature importances" />
              )}
            </Stack>
          </Card>
        );
      })}
    </Stack>
  );
}

type AuditEvent = { key: string; timestamp?: string; user?: string; username?: string; role?: string; action?: string;
  resource?: string; details?: Record<string, unknown> | string | null };

function detailText(d: AuditEvent['details']): string {
  if (!d) return '-';
  if (typeof d !== 'object') return String(d);
  const parts = Object.entries(d).map(([k, v]) => `${words(k)}: ${typeof v === 'object' ? JSON.stringify(v) : String(v)}`);
  return parts.join(', ') || '-';
}

const AUDIT_COLUMNS: Column<AuditEvent>[] = [
  { key: 'time', header: 'Time', numeric: true, minWidth: 170, rowHeader: true, render: e => (e.timestamp ? String(e.timestamp).slice(0, 19).replace('T', ' ') : '-') },
  { key: 'user', header: 'User', minWidth: 140, render: e => e.user || e.username || '-' },
  { key: 'role', header: 'Role', render: e => <span className="ui-capitalize">{e.role || '-'}</span> },
  { key: 'action', header: 'Action', minWidth: 160, render: e => words(e.action) || '-' },
  { key: 'resource', header: 'Resource', minWidth: 160, render: e => e.resource || '-' },
  { key: 'details', header: 'Details', minWidth: 220, render: e => detailText(e.details) },
];

function AuditLogTab({ events, state, view, onChange, onRetry }:
  { events: any[]; state: 'ok' | 'forbidden' | 'error'; view: View; onChange: (v: Partial<View>) => void; onRetry: () => void }) {
  if (state === 'forbidden') {
    return (
      <Alert tone="info" role={null} title="The audit log is not available for this account">
        Demo accounts that are view-only cannot read the audit log. The other admin sections stay open.
      </Alert>
    );
  }
  if (state === 'error') {
    return (
      <Alert tone="danger" title="Could not load the audit log" action={<Button icon="refresh" onClick={onRetry}>Try again</Button>}>
        The audit log is not available right now.
      </Alert>
    );
  }
  const rows: AuditEvent[] = events.map((e, i) => ({ ...e, key: `${i}-${e.timestamp ?? ''}` }));
  const roles = Array.from(new Set(rows.map(e => e.role).filter(Boolean) as string[])).sort();
  const actions = Array.from(new Set(rows.map(e => e.action).filter(Boolean) as string[])).sort();
  const filtered = rows.filter(e => (!view.role || e.role === view.role) && (!view.action || e.action === view.action));
  const pages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const page = Math.min(view.page, pages);
  const shown = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const filteredOn = view.role || view.action;
  const option = (value: string, known: string[]) => (value && !known.includes(value) ? [value, ...known] : known);

  return (
    <Card title="Audit log" description={`The latest ${events.length} events, newest first. Patients appear by MRN only.`}>
      <Stack gap={4}>
        <FilterBar label="Filter the audit log">
          <Field label="Role">
            <Select value={view.role} onChange={e => onChange({ role: e.target.value, page: 1 })}>
              <option value="">All roles</option>
              {option(view.role, roles).map(r => <option key={r} value={r}>{r}</option>)}
            </Select>
          </Field>
          <Field label="Action">
            <Select value={view.action} onChange={e => onChange({ action: e.target.value, page: 1 })}>
              <option value="">All actions</option>
              {option(view.action, actions).map(a => <option key={a} value={a}>{words(a)}</option>)}
            </Select>
          </Field>
        </FilterBar>
        <p className="ui-text-secondary" aria-live="polite">
          {filtered.length === 0 ? 'No events' : `Showing ${(page - 1) * PAGE_SIZE + 1} to ${(page - 1) * PAGE_SIZE + shown.length} of ${filtered.length} events`}
          {filteredOn ? ' matching the filters' : ''}.
        </p>
        <DataTable caption="Audit events" captionHidden columns={AUDIT_COLUMNS} rows={shown} rowKey={e => e.key}
          emptyTitle={filteredOn ? 'No events match these filters' : 'No audit events yet'}
          emptyDescription={filteredOn ? 'Change or clear the filters to see more.' : 'Events appear here as staff use the system.'} />
        {(filteredOn || pages > 1) && (
          <Cluster justify="between">
            {filteredOn ? <Button icon="x" onClick={() => onChange({ role: '', action: '', page: 1 })}>Clear filters</Button> : <span />}
            {pages > 1 && (
              <Cluster gap={2}>
                {page > 1 && <Button icon="arrow-left" onClick={() => onChange({ page: page - 1 })}>Previous page</Button>}
                <span className="ui-text-secondary ui-tabular">Page {page} of {pages}</span>
                {page < pages && <Button icon="chevron-right" onClick={() => onChange({ page: page + 1 })}>Next page</Button>}
              </Cluster>
            )}
          </Cluster>
        )}
      </Stack>
    </Card>
  );
}

type DemoLead = { email?: string; email_masked?: string; created_at: string | null; consent: boolean };
type LeadsPage = { leads: DemoLead[]; total: number; page: number; page_size: number; masked: boolean; retention_days: number };

const LEAD_COLUMNS: Column<DemoLead & { key: string }>[] = [
  { key: 'time', header: 'Signed in', numeric: true, minWidth: 170, rowHeader: true,
    render: l => (l.created_at ? String(l.created_at).slice(0, 19).replace('T', ' ') : '-') },
  { key: 'email', header: 'Email', minWidth: 220, render: l => l.email ?? l.email_masked ?? '-' },
  { key: 'consent', header: 'Follow-up consent', render: l => (l.consent ? 'Yes' : 'No') },
];

// The emails visitors entered on the sign-in page to open a demo account (GET /admin/demo-leads), newest first
function DemoLeadsTab({ page, onPage }: { page: number; onPage: (page: number) => void }) {
  const [data, setData] = useState<LeadsPage | null>(null);
  const [state, setState] = useState<'loading' | 'ok' | 'error'>('loading');

  const load = () => {
    setState('loading');
    api(`/admin/demo-leads?page=${page}&page_size=${PAGE_SIZE}`)
      .then(r => { setData(r); setState('ok'); })
      .catch(() => setState('error'));
  };
  useEffect(load, [page]);

  if (state === 'loading') return <Stack gap={6}><Skeleton label="Loading..." height={120} /><Skeleton lines={4} height={44} /></Stack>;
  if (state === 'error' || !data) {
    return (
      <Alert tone="danger" title="Could not load the demo sign-ins" action={<Button icon="refresh" onClick={load}>Try again</Button>}>
        The list of demo sign-ins is not available right now.
      </Alert>
    );
  }
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  const rows = data.leads.map((l, i) => ({ ...l, key: `${i}-${l.created_at ?? ''}` }));
  return (
    <Card title="Demo sign-ins"
      description={`Emails entered on the sign-in page to open a demo account, newest first. Each is deleted after ${data.retention_days} days.`}>
      <Stack gap={4}>
        {data.masked && (
          <Alert tone="info" role={null}>
            Addresses are masked for the demo admin account. A real admin account sees them in full.
          </Alert>
        )}
        <p className="ui-text-secondary" aria-live="polite">
          {data.total === 0 ? 'No demo sign-ins' : `Showing ${(data.page - 1) * data.page_size + 1} to ${(data.page - 1) * data.page_size + rows.length} of ${data.total} demo sign-ins`}.
        </p>
        <DataTable caption="Demo sign-in emails" captionHidden columns={LEAD_COLUMNS} rows={rows} rowKey={l => l.key}
          emptyTitle="No demo sign-ins yet"
          emptyDescription="Each email a visitor enters to open a demo account appears here until it is deleted." />
        {pages > 1 && (
          <Cluster justify="end" gap={2}>
            {page > 1 && <Button icon="arrow-left" onClick={() => onPage(page - 1)}>Previous page</Button>}
            <span className="ui-text-secondary ui-tabular">Page {page} of {pages}</span>
            {page < pages && <Button icon="chevron-right" onClick={() => onPage(page + 1)}>Next page</Button>}
          </Cluster>
        )}
      </Stack>
    </Card>
  );
}
