'use client';
import { useState, useEffect, useCallback, useId, useRef } from 'react';
import Link from 'next/link';
import Nav from '../../../components/Nav';
import {
  Alert, Badge, Button, Card, DataTable, EmptyState, Field, FilterBar, Input, PageContainer, PageHeader, RiskBadge,
  Select, Skeleton, Stack, type Column,
} from '../../../components/ui';
import { HIDDEN } from '../../../components/clinical/IdentityStrip';
import { formatDate, num, sentence, sexLabel, targetLabel } from '../../../components/clinical/format';
import '../../../components/clinical/clinical.css';
import { RoleGate } from '../../../components/RoleDenied';
import { api } from '../../../lib/api';
import { loadMe } from '../../../lib/session';
import { formatPercent, isUncalibrated, levelFor, rankLabel, rankOf, topRisk } from '../../../lib/risk';

const ARCHETYPES = ['excellent', 'good', 'moderate', 'poor', 'erratic'];
const SORTS = [
  { value: 'last_name', label: 'Name' },
  { value: 'age', label: 'Age' },
  { value: 'bmi', label: 'BMI' },
  { value: 'n_sdoh_risks', label: 'Social risk factors' },
];
// FR-3.3.1: model targets, offered only to roles with view_predictions (the server refuses the others)
const RISK_SORTS = [
  { value: 'er_visit_30d', label: 'ER visit risk, 30 days' },
  { value: 'care_need_30d', label: 'Care need risk, 30 days' },
  { value: 'care_need_90d', label: 'Care need risk, 90 days' },
];
// FR-3.3.1: adherence (view_adherence) and trust score (view_trust_scores), each only for a role that holds it
const ADHERENCE_SORT = { value: 'adherence_rate_90d', label: 'Doses taken, last 90 days' };
const TRUST_SORT = { value: 'trust_score', label: 'Trust score (lowest medication)' };
const ALL_SORTS = [...SORTS, ADHERENCE_SORT, TRUST_SORT, ...RISK_SORTS];
const PAGE_SIZE = 50;

// Filters, sort and page live in the page URL so a view can be bookmarked and the Back button restores it. The
// search text does not: it can be a patient name, and names never go into page URLs.
function readUrl() {
  const sp = new URLSearchParams(window.location.search);
  const sort = sp.get('sort') || '';
  const page = Number(sp.get('page'));
  return {
    archetype: ARCHETYPES.includes(sp.get('group') || '') ? sp.get('group')! : '',
    sortBy: ALL_SORTS.some(s => s.value === sort) ? sort : 'last_name',
    sortDir: sp.get('dir') === 'desc' ? 'desc' : 'asc',
    page: Number.isInteger(page) && page > 1 ? page : 1,
  };
}

function writeUrl(archetype: string, sortBy: string, sortDir: string, page: number) {
  const sp = new URLSearchParams();
  if (archetype) sp.set('group', archetype);
  if (sortBy !== 'last_name') sp.set('sort', sortBy);
  if (sortDir !== 'asc') sp.set('dir', sortDir);
  if (page > 1) sp.set('page', String(page));
  const qs = sp.toString();
  const next = `${window.location.pathname}${qs ? `?${qs}` : ''}`;
  if (next !== `${window.location.pathname}${window.location.search}`) window.history.replaceState(null, '', next);
}

function PatientsPage() {
  const [mounted, setMounted] = useState(false);
  const [data, setData] = useState<any>({ patients: [], total: 0, page: 1, total_pages: 1 });
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [sortBy, setSortBy] = useState('last_name');
  const [sortDir, setSortDir] = useState('asc');
  const [archetype, setArchetype] = useState('');
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const latest = useRef(0);
  const [riskSorts, setRiskSorts] = useState(false);
  const [perms, setPerms] = useState<string[]>([]);
  const pagerId = useId();

  useEffect(() => {
    const u = readUrl();
    setArchetype(u.archetype); setSortBy(u.sortBy); setSortDir(u.sortDir); setPage(u.page);
    setMounted(true);
  }, []);

  useEffect(() => {
    loadMe().then(me => {
      setRiskSorts((me.permissions || []).includes('view_predictions'));
      setPerms(me.permissions || []);
    }).catch(() => {});
  }, []);

  const fetchPatients = useCallback(async () => {
    if (!mounted) return;
    writeUrl(archetype, sortBy, sortDir, page);
    const ticket = ++latest.current;
    setLoading(true);
    setFailed(false);
    try {
      const params = new URLSearchParams({
        q: query, page: String(page), page_size: String(PAGE_SIZE),
        sort_by: sortBy, sort_dir: sortDir,
      });
      if (archetype) params.set('archetype', archetype);
      const res = await api(`/patients?${params}`);
      // a slower answer to an older search never replaces a newer one
      if (ticket === latest.current) setData(res);
    } catch {
      if (ticket === latest.current) setFailed(true);
    }
    if (ticket === latest.current) setLoading(false);
  }, [mounted, query, page, sortBy, sortDir, archetype]);

  useEffect(() => { fetchPatients(); }, [fetchPatients]);

  if (!mounted) return null;

  const patients: any[] = data.patients || [];
  // the list route returns model risk to the admin only; other roles get no risk column
  const showRisk = patients.some(p => p.risk_scores != null);
  const deidentified = patients.length > 0 && patients.every(p => !p.first_name && !p.last_name);
  const filtered = !!(query || archetype);

  // Uncalibrated targets are ranked against the other patients on this page.
  const riskCell = (p: any) => {
    const top = topRisk(p.risk_scores);
    if (!top) return <RiskBadge level={null} />;
    if (!isUncalibrated(p.risk_calibrated, top.target)) {
      return <RiskBadge level={levelFor(top.prob)} value={`${formatPercent(top.prob)}, ${targetLabel(top.target)}`} />;
    }
    const all = patients.map(q => q.risk_scores?.[top.target]).filter(v => Number.isFinite(Number(v))).map(Number);
    return <Badge tone="neutral" icon="info">{rankLabel(rankOf(top.prob, all), all.length)}, {targetLabel(top.target)}</Badge>;
  };

  // FR-3.3.1: the nightly stored score per target as a band, with its model version and scored date. The server
  // sends stored_risk to the roles that see model risk only (physician and admin); no model runs for this column.
  const showBands = patients.some(p => 'stored_risk' in p);
  const bandsUnavailable = data.stored_risk_status === 'unavailable';
  const bandCell = (p: any) => {
    const stored = Object.entries(p.stored_risk || {}) as [string, any][];
    if (!stored.length) {
      return <span className="ui-text-secondary">{bandsUnavailable ? 'Unavailable' : 'Not scored yet'}</span>;
    }
    const versions = Array.from(new Set(stored.map(([, v]) => v.model_version))).join(', ');
    const dates = Array.from(new Set(stored.map(([, v]) => formatDate(v.scored_at)))).join(', ');
    return (
      <div className="cl-bands">
        <ul className="cl-bands__list">
          {stored.map(([t, v]) => (
            <li key={t} className="cl-bands__item">
              <span>{targetLabel(t)}</span>
              {v.band ? <RiskBadge level={v.band} />
                : <Badge tone="neutral" icon="info">No band (uncalibrated score)</Badge>}
            </li>
          ))}
        </ul>
        <span className="cl-bands__meta ui-text-secondary">Model {versions}, scored {dates} (UTC)</span>
      </div>
    );
  };

  const columns: Column<any>[] = [
    deidentified
      ? { key: 'mrn', header: 'MRN', rowHeader: true, render: p => <span className="ui-tabular">{p.mrn}</span> }
      : { key: 'name', header: 'Name', rowHeader: true, minWidth: 160, render: p => {
        const name = [p.first_name, p.last_name].filter(Boolean).join(' ') || HIDDEN;
        return p.patient_id ? <Link className="cl-row-link" href={`/patient/${p.patient_id}`}>{name}</Link> : name;
      } },
    ...(deidentified ? [{ key: 'name', header: 'Name', render: () => HIDDEN }] : []),
    ...(showBands ? [{ key: 'stored_risk', header: 'Nightly risk band', minWidth: 200, render: bandCell }] : []),
    { key: 'age', header: 'Age', numeric: true, minWidth: 96, render: p => (p.age != null ? `${p.age} years` : '-') },
    { key: 'gender', header: 'Sex', render: p => sexLabel(p.gender) },
    ...('race' in (patients[0] || {}) ? [{ key: 'race', header: 'Race', render: (p: any) => sentence(p.race) || '-' }] : []),
    { key: 'bmi', header: 'BMI (kg/m²)', numeric: true, render: p => num(p.bmi, 1) },
    ...('n_sdoh_risks' in (patients[0] || {})
      ? [{ key: 'n_sdoh_risks', header: 'Social risk factors', numeric: true, render: (p: any) => num(p.n_sdoh_risks) }] : []),
    ...('insurance_type' in (patients[0] || {})
      ? [{ key: 'insurance_type', header: 'Insurance', render: (p: any) => sentence(p.insurance_type) || '-' }] : []),
    { key: 'adherence_archetype', header: 'Adherence group', render: p => sentence(p.adherence_archetype) || '-' },
    ...(showRisk ? [{ key: 'risk', header: 'Top model risk', render: riskCell }] : []),
  ];

  const total = Number(data.total || 0);
  const totalPages = Math.max(1, Number(data.total_pages || 1));
  const clear = () => { setQuery(''); setArchetype(''); setPage(1); };

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Patients"
          description={loading && !patients.length ? 'Loading patients' : `${num(total)} ${total === 1 ? 'patient' : 'patients'}${filtered ? ' match these filters' : ' you can see'}`} />

        <Stack gap={6}>
          <Card>
            <FilterBar label="Find and sort patients">
              <Field label="Search patients by name or patient ID" hint="A name such as Abbe, or a patient ID">
                <Input type="text" value={query} onChange={e => { setQuery(e.target.value); setPage(1); }} />
              </Field>
              <Field label="Adherence group">
                <Select value={archetype} onChange={e => { setArchetype(e.target.value); setPage(1); }}>
                  <option value="">All groups</option>
                  {ARCHETYPES.map(a => <option key={a} value={a}>{sentence(a)}</option>)}
                </Select>
              </Field>
              <Field label="Sort by">
                <Select value={sortBy} onChange={e => { setSortBy(e.target.value); setPage(1); }}>
                  {[...SORTS,
                    ...(perms.includes('view_adherence') || sortBy === ADHERENCE_SORT.value ? [ADHERENCE_SORT] : []),
                    ...(perms.includes('view_trust_scores') || sortBy === TRUST_SORT.value ? [TRUST_SORT] : []),
                    ...(riskSorts || RISK_SORTS.some(r => r.value === sortBy) ? RISK_SORTS : [])]
                    .map(s => <option key={s.value} value={s.value}>{s.label}</option>)}
                </Select>
              </Field>
              <Field label="Order">
                <Select value={sortDir} onChange={e => { setSortDir(e.target.value); setPage(1); }}>
                  <option value="asc">Ascending</option>
                  <option value="desc">Descending</option>
                </Select>
              </Field>
            </FilterBar>
          </Card>

          {failed ? (
            <Alert tone="danger" title="The patient list could not be loaded."
              action={<Button icon="refresh" onClick={fetchPatients}>Try again</Button>}>
              Your filters are kept. Check your connection, then try again.
            </Alert>
          ) : loading && !patients.length ? (
            <Skeleton label="Loading patients" lines={8} height={44} />
          ) : patients.length === 0 ? (
            <EmptyState title={filtered ? 'No patients match these filters.' : 'No patients to show yet.'}
              description={filtered ? 'Check the spelling, or clear the filters to see every patient you can see.' : undefined}
              action={filtered ? <Button icon="x" onClick={clear}>Clear filters</Button> : undefined} />
          ) : (
            <div aria-busy={loading || undefined}>
              <DataTable caption={`Patients, sorted by ${ALL_SORTS.find(s => s.value === sortBy)?.label.toLowerCase()} ${sortDir === 'asc' ? 'ascending' : 'descending'}, page ${data.page || page} of ${totalPages}`}
                rows={patients} rowKey={p => p.patient_id || p.mrn} columns={columns} emptyTitle="" captionHidden maxHeight={null} />
            </div>
          )}

          {!failed && patients.length > 0 && totalPages > 1 && (
            <nav className="cl-pager" aria-label="Pages">
              <Button icon="arrow-left" disabled={page <= 1} aria-describedby={pagerId} onClick={() => setPage(p => p - 1)}>
                Previous page
              </Button>
              <span id={pagerId} className="ui-text-secondary ui-tabular" aria-live="polite">
                Page {data.page || page} of {totalPages}
              </span>
              <Button icon="chevron-right" disabled={page >= totalPages} aria-describedby={pagerId}
                onClick={() => setPage(p => p + 1)}>
                Next page
              </Button>
            </nav>
          )}
        </Stack>
      </PageContainer>
    </div>
  );
}

// Who may open this page is set in ROUTE_ACCESS (lib/roles.ts): other roles get the shared denied state first.
export default function GuardedPage() {
  return <RoleGate route="/dashboard/patients"><PatientsPage /></RoleGate>;
}
