'use client';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { RecordRefillDialog } from '../clinical/RecordDialogs';
import { isSimulated, SimulatedBadge } from '../clinical/Simulated';
import { api, isForbidden } from '../../lib/api';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, pretty } from './PortalPage';
import InteractionCheck from './InteractionCheck';
import PrescriptionQueue from './PrescriptionQueue';
import {
  Alert, Badge, Button, Card, DataTable, EmptyState, Field, FilterBar, Input, Select, Skeleton, Stack, Stat, StatGroup,
  type Column, type Tone,
} from '../ui';

// Pharmacist home: per-medication inventory (GET /pharmacy/inventory, aggregates only), the patient list
// (pharmacy is shared, so every patient), and one patient's medications, adherence and refills from
// GET /patients/{id}, which the server redacts to the medication view. Refill problems are recorded with
// POST /patients/{id}/refill-flags (permission flag_refills). Prescriptions patients sent from their portal wait
// in PrescriptionQueue for a confirm or reject. InteractionCheck checks the chosen patient's medicine pairs against
// FDA label text (GET /patients/{id}/interaction-check, permission check_interactions).
// Only the fields named below are ever rendered (name, MRN, age, medications, adherence, refills), so a
// diagnosis, lab, vital, note, contact detail or prediction never reaches the page even if a payload carried one.
const ISSUES = [
  { value: 'late_refill', label: 'Late refill' },
  { value: 'missed_pickup', label: 'Missed pickup' },
  { value: 'supply_gap', label: 'Supply gap' },
  { value: 'other', label: 'Other' },
];

// a refill due within this many days counts as due soon
const DUE_SOON_DAYS = 7;
// the patient list scrolls inside this height; its loading placeholder is the same height, so nothing moves
const PATIENT_LIST_HEIGHT = 480;

function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || !Number.isFinite(days)) return '-';
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

// whole days from one ISO date to another (negative when `to` is earlier)
function daysBetween(from: string, to: string): number {
  return Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86400000);
}

function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

const count = (n: number) => n.toLocaleString('en-US');

// "insulin_glargine" reads "Insulin glargine" (sentence case, not title case)
function sentence(s: string | null | undefined): string {
  const t = pretty(s);
  return t.charAt(0).toUpperCase() + t.slice(1);
}

function plural(n: number, one: string, many = `${one}s`) {
  return `${count(n)} ${n === 1 ? one : many}`;
}

type Inventory = { medication_name: string; active_patients: number; refills_90d: number; late_refills_90d: number;
  avg_supply_days: number | null };
type PatientRow = { patient_id: string; mrn: string; first_name: string; last_name: string; age: number | null };

export default function PharmacyHome({ me }: { me: Me }) {
  const [inventory, setInventory] = useState<Inventory[] | null>(null);
  const [invError, setInvError] = useState('');
  const [invTry, setInvTry] = useState(0);
  const [patients, setPatients] = useState<PatientRow[] | null>(null);
  const [listError, setListError] = useState(false);
  const [listTry, setListTry] = useState(0);
  const [q, setQ] = useState('');
  const [selected, setSelected] = useState<any>(null);
  const [selectedId, setSelectedId] = useState('');
  const [detailError, setDetailError] = useState('');
  const detailHeading = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    setInvError('');
    setInventory(null);
    api('/pharmacy/inventory').then(r => setInventory(r.medications || []))
      .catch(err => setInvError(isForbidden(err) ? FORBIDDEN_TEXT : 'Inventory is not available right now.'));
  }, [invTry]);

  useEffect(() => {
    const t = setTimeout(() => {
      const params = new URLSearchParams({ q, page_size: '50', sort_by: 'last_name', sort_dir: 'asc' });
      setListError(false);
      api(`/patients?${params}`).then(r => setPatients(r.patients || [])).catch(() => {
        setPatients([]);
        setListError(true);
      });
    }, 250);
    return () => clearTimeout(t);
  }, [q, listTry]);

  async function open(id: string) {
    setDetailError('');
    setSelectedId(id);
    setSelected({ loading: true });
    try {
      setSelected(await api(`/patients/${encodeURIComponent(id)}`));
      // move to the chosen patient's medications, so keyboard and screen reader users land on them
      requestAnimationFrame(() => detailHeading.current?.focus());
    } catch (err) {
      setSelected(null);
      setDetailError(isForbidden(err) ? FORBIDDEN_TEXT : 'This patient could not be loaded.');
    }
  }

  const patientColumns: Column<PatientRow>[] = [
    // the name is the button, so the action stays in view on a phone where the table scrolls sideways
    { key: 'name', header: 'Patient', rowHeader: true, minWidth: 180,
      render: p => (
        <Button variant={p.patient_id === selectedId ? 'primary' : 'secondary'} icon="chevron-right"
          aria-current={p.patient_id === selectedId ? 'true' : undefined} onClick={() => open(p.patient_id)}
          aria-label={`View refills for ${p.first_name} ${p.last_name}`}>
          {p.first_name} {p.last_name}
        </Button>
      ) },
    { key: 'mrn', header: 'MRN', minWidth: 140 },
    { key: 'age', header: 'Age', numeric: true, render: p => (p.age ?? '-') },
  ];

  let detail: ReactNode;
  if (detailError) {
    detail = detailError === FORBIDDEN_TEXT ? <Notice text={detailError} /> : (
      <Alert tone="danger" title="Could not load this patient"
        action={<Button icon="refresh" onClick={() => open(selectedId)}>Try again</Button>}>
        {detailError}
      </Alert>
    );
  } else if (!selected) {
    detail = (
      <EmptyState title="No patient chosen yet"
        description="Choose a patient's name above to see their medications, adherence and refill dates." />
    );
  } else if (selected.loading) {
    detail = <Stack gap={3}><Skeleton label="Loading medications..." height={48} /><Skeleton lines={3} height={44} /></Stack>;
  } else {
    detail = <PatientMeds patient={selected} canFlag={can(me, 'flag_refills')} canRecord={can(me, 'record_refills')}
      onRecorded={() => api(`/patients/${encodeURIComponent(selectedId)}`).then(setSelected).catch(() => {})} />;
  }

  const detailTitle = selected && !selected.loading
    ? <span ref={detailHeading} tabIndex={-1}>Medications for {selected.first_name} {selected.last_name}</span>
    : 'Medications and refills';

  return (
    <Stack gap={6}>
      <InventorySummary inventory={inventory} failed={!!invError} />

      <Card title="Patients" description="Choose a patient's name to check their refills and report a problem.">
        <FilterBar label="Find a patient">
          <Field label="Search patients" hint="Name or MRN">
            <Input id="pharmacy-search" type="search" value={q} onChange={e => setQ(e.target.value)} />
          </Field>
        </FilterBar>
        {listError ? (
          <Alert tone="danger" title="Could not load patients"
            action={<Button icon="refresh" onClick={() => setListTry(n => n + 1)}>Try again</Button>}>
            The patient list is not available right now.
          </Alert>
        ) : !patients ? (
          <Skeleton label="Loading patients..." height={PATIENT_LIST_HEIGHT} />
        ) : (
          <DataTable caption={q ? `Patients matching "${q}", by last name` : 'Patients, by last name'} captionHidden
            columns={patientColumns} rows={patients} rowKey={p => p.patient_id} maxHeight={PATIENT_LIST_HEIGHT}
            emptyTitle={q ? 'No patients match this search' : 'No patients yet'}
            emptyDescription={q ? 'Check the spelling or search by MRN.' : 'Patients appear here once they are registered.'} />
        )}
      </Card>

      <Card title={detailTitle}>{detail}</Card>

      {selected && !selected.loading && can(me, 'check_interactions') && <InteractionCheck patientId={selectedId} />}

      <Card title="Inventory" description="Refills by medication in the last 90 days, most late refills first.">
        {invError ? (
          invError === FORBIDDEN_TEXT ? <Notice text={invError} /> : (
            <Alert tone="danger" title="Could not load inventory"
              action={<Button icon="refresh" onClick={() => setInvTry(n => n + 1)}>Try again</Button>}>
              {invError}
            </Alert>
          )
        ) : !inventory ? (
          <Skeleton label="Loading inventory..." lines={4} height={44} />
        ) : (
          <InventoryTable inventory={inventory} />
        )}
      </Card>

      {/* last on the page, so the rows arriving never move the cards above */}
      <PrescriptionQueue me={me} />
    </Stack>
  );
}

// The figures that tell the pharmacist where refill work is piling up, from the inventory aggregates.
function InventorySummary({ inventory, failed }: { inventory: Inventory[] | null; failed: boolean }) {
  if (failed) return null;
  if (!inventory) {
    // the same three figures with placeholder values, so the page below does not move when they arrive
    const value = <Skeleton width="60%" height={38} />;
    const detail = <Skeleton width="80%" height={21} />;
    return (
      <StatGroup label="Refills in the last 90 days">
        <Stat label="Late refills" value={value} detail={detail} />
        <Stat label="All refills" value={value} detail={detail} />
        <Stat label="Most late refills" value={value} detail={detail} />
      </StatGroup>
    );
  }
  if (inventory.length === 0) return null;
  const late = inventory.reduce((s, m) => s + (Number(m.late_refills_90d) || 0), 0);
  const refills = inventory.reduce((s, m) => s + (Number(m.refills_90d) || 0), 0);
  const worst = [...inventory].sort((a, b) => b.late_refills_90d - a.late_refills_90d)[0];
  return (
    <StatGroup label="Refills in the last 90 days">
      <Stat label="Late refills" value={count(late)} detail={`Last 90 days, ${plural(inventory.length, 'medication')}`} />
      <Stat label="All refills" value={count(refills)} detail="Last 90 days" />
      {worst.late_refills_90d > 0 && (
        <Stat label="Most late refills" value={count(worst.late_refills_90d)}
          detail={`${sentence(worst.medication_name)}, last 90 days`} />
      )}
    </StatGroup>
  );
}

function InventoryTable({ inventory }: { inventory: Inventory[] }) {
  const rows = [...inventory].sort((a, b) => b.late_refills_90d - a.late_refills_90d);
  const columns: Column<Inventory>[] = [
    { key: 'medication_name', header: 'Medication', rowHeader: true, minWidth: 160,
      render: m => sentence(m.medication_name) },
    { key: 'late_refills_90d', header: 'Late refills', numeric: true, render: m => count(m.late_refills_90d) },
    { key: 'refills_90d', header: 'Refills', numeric: true, render: m => count(m.refills_90d) },
    { key: 'active_patients', header: 'Patients on it', numeric: true, render: m => count(m.active_patients) },
    { key: 'avg_supply_days', header: 'Average supply (days)', numeric: true,
      render: m => (m.avg_supply_days == null ? 'No data' : count(m.avg_supply_days)) },
  ];
  return (
    <DataTable caption="Refills by medication in the last 90 days, most late refills first" captionHidden columns={columns}
      rows={rows} rowKey={m => m.medication_name} maxHeight={null}
      emptyTitle="No refills in the last 90 days"
      emptyDescription="Medications appear here once refills are recorded." />
  );
}

type MedRow = {
  key: string; name: string; stopped: boolean; adherence: number | null; lastRefill: string | null;
  lastRefillSimulated: boolean; daysLate: number | null; nextDue: string | null; status: RefillStatus; overdueDays: number;
};
type RefillStatus = 'overdue' | 'due_soon' | 'no_refill' | 'on_track' | 'stopped';

// One colour per status; the order is the work order (overdue first).
const STATUS: Record<RefillStatus, { text: string; tone: Tone; rank: number }> = {
  overdue: { text: 'Overdue', tone: 'warning', rank: 0 },
  due_soon: { text: 'Due this week', tone: 'info', rank: 1 },
  no_refill: { text: 'No refill on record', tone: 'neutral', rank: 2 },
  on_track: { text: 'On track', tone: 'success', rank: 3 },
  stopped: { text: 'Stopped', tone: 'neutral', rank: 4 },
};

function PatientMeds({ patient, canFlag, canRecord, onRecorded }:
  { patient: any; canFlag: boolean; canRecord: boolean; onRecorded: () => void }) {
  const [recording, setRecording] = useState('');
  const [saved, setSaved] = useState('');
  const adherence: Record<string, number> = {};
  (patient.adherence_summary || []).forEach((a: any) => { adherence[a.medication_name] = a.adherence_pct; });
  const lastRefill: Record<string, any> = {};
  (patient.refills || []).forEach((r: any) => {
    if (!lastRefill[r.medication_name] || r.refill_date > lastRefill[r.medication_name].refill_date) lastRefill[r.medication_name] = r;
  });
  const today = todayIso();

  const rows: MedRow[] = (patient.medications || []).map((m: any) => {
    const r = lastRefill[m.medication_name];
    const late = r && r.actual_gap_days != null && r.expected_gap_days != null && r.actual_gap_days > r.expected_gap_days;
    const due = r ? addDays(r.refill_date, Number(r.supply_days)) : null;
    const nextDue = due && due !== '-' ? due : null;
    const left = nextDue ? daysBetween(today, nextDue) : null;
    let status: RefillStatus;
    if (m.active === false) status = 'stopped';
    else if (!r) status = 'no_refill';
    else if (left != null && left < 0) status = 'overdue';
    else if (left != null && left <= DUE_SOON_DAYS) status = 'due_soon';
    else status = 'on_track';
    return {
      key: m.medication_id || m.medication_name, name: m.medication_name, stopped: m.active === false,
      adherence: adherence[m.medication_name] ?? null, lastRefill: r ? r.refill_date : null,
      lastRefillSimulated: isSimulated(r),
      daysLate: late ? r.actual_gap_days - r.expected_gap_days : r ? 0 : null,
      nextDue, status, overdueDays: left != null && left < 0 ? -left : 0,
    };
  });
  rows.sort((a, b) => STATUS[a.status].rank - STATUS[b.status].rank || b.overdueDays - a.overdueDays
    || (a.nextDue || '').localeCompare(b.nextDue || ''));

  const columns: Column<MedRow>[] = [
    { key: 'name', header: 'Medication', rowHeader: true, minWidth: 150,
      render: m => sentence(m.name) },
    { key: 'status', header: 'Refill status',
      render: m => (m.status === 'stopped'
        ? <span className="ui-text-muted">Stopped</span>
        : <Badge tone={STATUS[m.status].tone}>{STATUS[m.status].text}</Badge>) },
    { key: 'next', header: 'Next due', minWidth: 130,
      render: m => (m.nextDue ? (
        <Stack gap={1}>
          <span>{m.nextDue}</span>
          {m.overdueDays > 0 && <span className="ui-text-sm ui-text-secondary">{plural(m.overdueDays, 'day')} overdue</span>}
        </Stack>
      ) : '-') },
    { key: 'last', header: 'Last refill', minWidth: 130,
      render: m => (m.lastRefill ? (
        <Stack gap={1}>
          <span>{m.lastRefill}{m.lastRefillSimulated && <> <SimulatedBadge /></>}</span>
          <span className="ui-text-sm ui-text-secondary">{m.daysLate ? `${plural(m.daysLate, 'day')} late` : 'On time'}</span>
        </Stack>
      ) : '-') },
    { key: 'adherence', header: 'Adherence', numeric: true, render: m => (m.adherence != null ? `${m.adherence}%` : 'No data') },
  ];
  if (canRecord) {
    columns.push({ key: 'record', header: 'Dispensed today', minWidth: 200,
      render: m => (m.stopped ? '-' : (
        <Button icon="plus" aria-label={`Record a refill of ${sentence(m.name)}`} onClick={() => setRecording(m.name)}>
          Record a refill
        </Button>
      )) });
  }
  if (canFlag) {
    columns.push({ key: 'flag', header: 'Report a refill problem', minWidth: 280,
      render: m => <FlagRefill patientId={patient.patient_id} medication={m.name} /> });
  }

  const overdue = rows.filter(r => r.status === 'overdue').length;
  return (
    <Stack gap={4}>
      <dl className="ui-dl">
        <div><dt>MRN</dt><dd>{patient.mrn}</dd></div>
        {patient.age != null && <div><dt>Age</dt><dd>{patient.age}</dd></div>}
        <div><dt>Overdue refills</dt><dd className="ui-tabular">{overdue}</dd></div>
      </dl>
      {saved && <p role="status"><Badge tone="success">{saved}</Badge></p>}
      <DataTable caption="Medications, overdue refills first" captionHidden columns={columns} rows={rows} rowKey={m => m.key}
        maxHeight={null} emptyTitle="No medications on file"
        emptyDescription="Medications appear here once a prescriber adds them." />
      {canRecord && (
        <RecordRefillDialog open={!!recording} onClose={() => setRecording('')} patientId={patient.patient_id}
          medication={recording}
          onSaved={() => { setSaved(`Refill of ${sentence(recording)} recorded.`); setRecording(''); onRecorded(); }} />
      )}
    </Stack>
  );
}

function FlagRefill({ patientId, medication }: { patientId: string; medication: string }) {
  const [issue, setIssue] = useState('late_refill');
  const [state, setState] = useState('');

  async function submit() {
    setState('Saving...');
    try {
      await api(`/patients/${encodeURIComponent(patientId)}/refill-flags`, {
        method: 'POST', body: JSON.stringify({ medication_name: medication, issue }),
      });
      setState('Flagged');
    } catch (err) {
      setState(isForbidden(err) ? 'Not allowed for your account' : 'Could not flag. Try again.');
    }
  }

  if (state === 'Flagged') {
    return (
      <span role="status">
        <Badge tone="success">Flagged: {ISSUES.find(i => i.value === issue)?.label.toLowerCase()}</Badge>
      </span>
    );
  }
  return (
    <Stack gap={1}>
      <div className="ui-cluster">
        <Select aria-label={`Refill issue for ${sentence(medication)}`} value={issue} onChange={e => setIssue(e.target.value)}>
          {ISSUES.map(i => <option key={i.value} value={i.value}>{i.label}</option>)}
        </Select>
        <Button icon="flag" onClick={submit} loading={state === 'Saving...'} loadingText="Flagging"
          aria-label={`Flag refill issue for ${sentence(medication)}`}>Flag</Button>
      </div>
      <span role="status" className="ui-text-sm ui-text-secondary">{state && state !== 'Saving...' ? state : ''}</span>
    </Stack>
  );
}
