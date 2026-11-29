'use client';
import { useEffect, useMemo, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, pretty } from './PortalPage';
import {
  Alert, Badge, Button, Card, DataTable, Icon, Input, Skeleton, Stack, Stat, StatGroup, type Column, type Tone,
} from '../ui';

// Coordinator home: care-team patients with name, contact and upcoming visits only (GET /schedule/care-team,
// redacted server side to the contact_scheduling view). No diagnoses, medications or risk are requested.
// An approved visit gets its date with POST /schedule/{rec_id}/visit-date (permission schedule_visits).
// Only the fields named below are ever rendered (name, MRN, email, city, state, ZIP, visits), so a diagnosis,
// lab, vital, medication or risk figure never reaches the page even if a payload carried one.

type VisitRow = {
  key: string; recId: string | null; patient: string; mrn: string; type: string; status: string;
  windowStart: string | null; windowEnd: string | null; date: string | null;
};
type ContactRow = { key: string; name: string; mrn: string; email: string; place: string };
type VisitState = 'needs_date' | 'booked' | 'pending' | 'self_reported';

// One colour per status; the order is the work order (visits that need a date first).
const STATUS: Record<VisitState, { text: string; tone: Tone; icon: boolean | 'clock'; rank: number }> = {
  needs_date: { text: 'Needs a date', tone: 'warning', icon: true, rank: 0 },
  booked: { text: 'Booked', tone: 'success', icon: true, rank: 1 },
  pending: { text: 'Awaiting approval', tone: 'neutral', icon: 'clock', rank: 2 },
  self_reported: { text: 'Added by the patient', tone: 'info', icon: true, rank: 3 },
};

// "follow_up" reads "Follow up" (sentence case, not title case)
function sentence(s: string | null | undefined): string {
  const t = pretty(s);
  return t.charAt(0).toUpperCase() + t.slice(1);
}

const isApproved = (status: string) => status === 'approved' || status === 'modified';

function stateOf(v: VisitRow, booked: string | null): VisitState {
  if (v.status === 'self_reported') return 'self_reported';
  if (!isApproved(v.status)) return 'pending';
  return booked ? 'booked' : 'needs_date';
}

export default function CoordinatorHome({ me }: { me: Me }) {
  const [rows, setRows] = useState<any[] | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  // dates booked on this page, by recommendation id; the list keeps its order so rows do not jump on save
  const [booked, setBooked] = useState<Record<string, string>>({});

  useEffect(() => {
    setError('');
    setRows(null);
    api('/schedule/care-team').then(r => setRows(r.patients || []))
      .catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Your patient list is not available right now.'));
  }, [attempt]);

  const visits = useMemo<VisitRow[]>(() => {
    const out: VisitRow[] = [];
    (rows || []).forEach(p => (p.upcoming_visits || []).forEach((v: any) => out.push({
      key: v.recommendation_id || `self-${p.patient_id || p.mrn}-${v.visit_type}-${v.visit_date}`,
      recId: v.recommendation_id || null, patient: `${p.first_name} ${p.last_name}`, mrn: p.mrn,
      type: v.visit_type, status: v.status, windowStart: v.window_start || null, windowEnd: v.window_end || null,
      date: v.visit_date || null,
    })));
    const rank = (v: VisitRow) => STATUS[stateOf(v, v.date)].rank;
    return out.sort((a, b) => rank(a) - rank(b)
      || (a.windowStart || a.date || '').localeCompare(b.windowStart || b.date || ''));
  }, [rows]);

  if (error) {
    if (error === FORBIDDEN_TEXT) return <Notice text={error} />;
    return (
      <Alert tone="danger" title="Could not load your care team"
        action={<Button icon="refresh" onClick={() => setAttempt(n => n + 1)}>Try again</Button>}>
        {error}
      </Alert>
    );
  }
  if (!rows) {
    return (
      <Stack gap={6}>
        <Skeleton label="Loading your care team..." height={96} />
        <Skeleton lines={4} height={44} />
      </Stack>
    );
  }

  const canSchedule = can(me, 'schedule_visits');
  const dateOf = (v: VisitRow) => (v.recId && booked[v.recId]) || v.date;
  const counts = { needs_date: 0, booked: 0, pending: 0, self_reported: 0 } as Record<VisitState, number>;
  visits.forEach(v => { counts[stateOf(v, dateOf(v))] += 1; });

  const contacts: ContactRow[] = rows.map(p => ({
    key: p.patient_id || p.mrn, name: `${p.first_name} ${p.last_name}`, mrn: p.mrn, email: p.email || '',
    place: [p.address_city, [p.address_state, p.address_zip].filter(Boolean).join(' ')].filter(Boolean).join(', '),
  }));

  const visitColumns: Column<VisitRow>[] = [
    { key: 'patient', header: 'Patient', rowHeader: true, minWidth: 170,
      render: v => (
        <Stack gap={1}>
          <span>{v.patient}</span>
          <span className="ui-text-sm ui-text-secondary">MRN {v.mrn}</span>
        </Stack>
      ) },
    { key: 'status', header: 'Status', minWidth: 190, render: v => {
      const s = STATUS[stateOf(v, dateOf(v))];
      return <Badge tone={s.tone} icon={s.icon}>{s.text}</Badge>;
    } },
    { key: 'type', header: 'Visit', minWidth: 120, render: v => sentence(v.type) },
    { key: 'window', header: 'Book between', minWidth: 220,
      render: v => (v.windowStart
        ? <span>{v.windowStart} to {v.windowEnd || '-'}</span>
        : <span className="ui-text-secondary">No window</span>) },
    { key: 'date', header: 'Visit date', minWidth: canSchedule ? 300 : 120,
      render: v => (canSchedule && v.recId && isApproved(v.status)
        ? <BookVisit visit={v} current={dateOf(v)} onBooked={d => setBooked(b => ({ ...b, [v.recId!]: d }))} />
        : <span>{dateOf(v) || '-'}</span>) },
  ];

  const contactColumns: Column<ContactRow>[] = [
    { key: 'name', header: 'Patient', rowHeader: true, minWidth: 160 },
    { key: 'mrn', header: 'MRN', minWidth: 140 },
    { key: 'email', header: 'Email', render: c => c.email || '-' },
    { key: 'place', header: 'City, state and ZIP', minWidth: 180, render: c => c.place || '-' },
  ];

  return (
    <Stack gap={6}>
      <StatGroup label="Visits for your care team">
        <Stat label="Visits that need a date" value={counts.needs_date} detail="Approved, no date booked yet" />
        <Stat label="Booked visits" value={counts.booked} />
        <Stat label="Awaiting clinician approval" value={counts.pending} />
        <Stat label="Patients on your care team" value={rows.length} />
      </StatGroup>

      <Card title="Upcoming visits" description="Visits that need a date come first. Book a date inside the window.">
        <DataTable caption="Upcoming visits, the ones that need a date first" captionHidden columns={visitColumns} rows={visits}
          rowKey={v => v.key} maxHeight={null}
          emptyTitle="No upcoming visits"
          emptyDescription="Visits appear here once a clinician approves a visit recommendation or a patient adds one at sign-up." />
      </Card>

      <Card title="Contact details">
        <DataTable caption="Contact details for your care team" captionHidden columns={contactColumns} rows={contacts}
          rowKey={c => c.key} maxHeight={null}
          emptyTitle="No patients on your care team yet"
          emptyDescription="Patients appear here when a clinician adds you to their care team." />
      </Card>
    </Stack>
  );
}

function BookVisit({ visit, current, onBooked }:
  { visit: VisitRow; current: string | null; onBooked: (date: string) => void }) {
  const [date, setDate] = useState(current || visit.windowStart || '');
  const [state, setState] = useState('');
  const [error, setError] = useState('');
  const label = `${pretty(visit.type)} visit for MRN ${visit.mrn}`;

  async function book() {
    if (!date) { setError('Enter a visit date.'); return; }
    setError('');
    setState('Saving...');
    try {
      const res = await api(`/schedule/${encodeURIComponent(visit.recId!)}/visit-date`, {
        method: 'POST', body: JSON.stringify({ visit_date: date }),
      });
      onBooked(res.visit_date);
      setState(`Booked for ${res.visit_date}`);
    } catch (err) {
      setState('');
      setError(isForbidden(err) ? 'Not allowed for your account.' : 'Could not book this date. Try again.');
    }
  }

  const errorId = `book-${visit.recId}-error`;
  return (
    <Stack gap={1}>
      <div className="ui-cluster">
        <Input type="date" value={date} onChange={e => setDate(e.target.value)} aria-label={`Date for the ${label}`}
          aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined} />
        <Button icon="calendar" onClick={book} loading={state === 'Saving...'} loadingText="Saving"
          aria-label={`${current ? 'Move' : 'Book'} the ${label}`}>
          {current ? 'Move' : 'Book'}
        </Button>
      </div>
      {error && (
        <p id={errorId} role="alert" className="ui-field__error">
          <Icon name="alert-octagon" size={18} />
          <span>{error}</span>
        </p>
      )}
      <span role="status" className="ui-text-sm ui-text-secondary">{state && state !== 'Saving...' ? state : ''}</span>
    </Stack>
  );
}
