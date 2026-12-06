'use client';
import { useCallback, useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { pretty } from './PortalPage';
import { Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Icon, Select, Field, Skeleton, Stack, Stat, StatGroup } from '../ui';

// FR-3.3.5: a family caregiver's page. GET /patients/me/caregiving lists the people who invited this caregiver;
// GET /patients/{id}/caregiver-summary is all it reads of each: upcoming reminders, adherence rates and approved
// visits. The server checks the patient's consent on every request, so access ends as soon as the patient removes it.
// A real caregiver can also end its own access (POST /patients/me/caregiving/{link_id}/end), after a confirmation; the
// shared demo caregiver only looks (can_end is false).
type Person = { link_id: string; patient_id: string; first_name: string | null };
type Summary = {
  reminders: { medication_name: string; time: string }[];
  adherence: {
    as_of: string | null; rate_7d: number | null; rate_30d: number | null; rate_90d: number | null;
    by_medication: { medication_name: string; rate_30d: number | null }[];
  };
  upcoming_visits: { visit_type: string; window_start: string | null; window_end: string | null;
    visit_date: string | null; status: string }[];
};

// "08:00" reads "8:00 AM"
export function clock(t: string): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(t || '');
  if (!m) return t;
  const h = Number(m[1]);
  return `${h % 12 || 12}:${m[2]} ${h < 12 ? 'AM' : 'PM'}`;
}

function rate(v: number | null): string {
  return v == null ? 'No answers' : `${v}%`;
}

function name(s: string): string {
  const p = pretty(s);
  return p ? p[0].toUpperCase() + p.slice(1) : p;
}

function when(v: Summary['upcoming_visits'][number]): string {
  if (v.visit_date) return `On ${v.visit_date}`;
  if (v.window_start && v.window_end) return `Between ${v.window_start} and ${v.window_end}, date not booked yet`;
  return 'Date not booked yet';
}

export const ENDED = 'You no longer have access to this person’s reminders. They may have removed it.';
export function youEnded(name: string | null): string {
  return `You stopped seeing ${name || 'this person'}’s reminders. They can invite you again.`;
}

export default function CaregiverHome() {
  const [people, setPeople] = useState<Person[] | null>(null);
  const [chosen, setChosen] = useState('');
  const [summary, setSummary] = useState<Summary | null>(null);
  const [state, setState] = useState<'idle' | 'loading' | 'ended' | 'failed'>('idle');
  const [listFailed, setListFailed] = useState(false);
  const [canEnd, setCanEnd] = useState(false);
  const [ending, setEnding] = useState(false);
  const [endBusy, setEndBusy] = useState(false);
  const [endError, setEndError] = useState('');
  const [ended, setEnded] = useState<string | null>(null);   // who the caregiver just stopped seeing

  const load = useCallback(() => api('/patients/me/caregiving')
    .then(res => {
      const rows: Person[] = res.patients || [];
      setPeople(rows);
      setCanEnd(!!res.can_end);
      setChosen(rows.length ? rows[0].patient_id : '');
    })
    .catch(() => setListFailed(true)), []);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    if (!chosen) return;
    setState('loading');
    setSummary(null);
    api(`/patients/${encodeURIComponent(chosen)}/caregiver-summary`)
      .then(res => { setSummary(res); setState('idle'); })
      .catch(err => setState(isForbidden(err) ? 'ended' : 'failed'));
  }, [chosen]);

  const person = people?.find(p => p.patient_id === chosen);

  async function endAccess() {
    if (!person) return;
    setEndBusy(true);
    setEndError('');
    try {
      await api(`/patients/me/caregiving/${encodeURIComponent(person.link_id)}/end`, { method: 'POST' });
      setEnding(false);
      setEnded(person.first_name || '');
      load();
    } catch {
      setEnding(false);
      setEndError('We could not stop your access. Try again in a moment.');
    } finally {
      setEndBusy(false);
    }
  }

  if (listFailed) return <Alert tone="warning">We could not load your page. Try again in a moment.</Alert>;
  if (people === null) return <Skeleton lines={3} height={20} label="Loading..." />;
  if (people.length === 0) {
    return (
      <Stack gap={4}>
        {ended !== null && <Alert tone="success">{youEnded(ended)}</Alert>}
        <EmptyState icon="inbox" title="No one has shared their reminders with you."
          description="When someone invites you and you accept, their reminders show here. If someone removed your access, they no longer show." />
      </Stack>
    );
  }

  return (
    <div className="ui-patient">
      <Stack gap={6}>
        <p className="ui-patient__lead">
          What {person?.first_name || 'this person'} shared with you: upcoming reminders, how often doses were taken,
          and approved visits. Nothing else on their record.
        </p>
        {people.length > 1 && (
          <Field label="Whose reminders">
            <Select value={chosen} onChange={e => { setChosen(e.target.value); setEnded(null); setEndError(''); }}>
              {people.map(p => <option key={p.patient_id} value={p.patient_id}>{p.first_name || 'Patient'}</option>)}
            </Select>
          </Field>
        )}
        {state === 'loading' && <Skeleton lines={4} height={20} label="Loading reminders" />}
        {state === 'ended' && <Alert tone="warning">{ENDED}</Alert>}
        {state === 'failed' && <Alert tone="warning">We could not load this page. Try again in a moment.</Alert>}
        {ended !== null && <Alert tone="success">{youEnded(ended)}</Alert>}
        {endError && <Alert tone="danger">{endError}</Alert>}
        {summary && (
          <>
            <Card title="Upcoming reminders">
              {summary.reminders.length === 0 ? (
                <EmptyState icon="pill" title="No reminders set." />
              ) : (
                <ul className="ui-list" aria-label="Upcoming reminders">
                  {summary.reminders.map(r => (
                    <li key={`${r.time}-${r.medication_name}`} className="ui-list__item">
                      <p className="ui-dose__schedule">
                        <Icon name="clock" size={18} />
                        <span><strong>{clock(r.time)}</strong> {name(r.medication_name)}</span>
                      </p>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
            <Card title="How often doses were taken"
              description={summary.adherence.as_of ? `Share of doses taken, up to ${summary.adherence.as_of}.` : undefined}>
              {summary.adherence.as_of ? (
                <Stack gap={4}>
                  <StatGroup>
                    <Stat label="Last 7 days" value={rate(summary.adherence.rate_7d)} />
                    <Stat label="Last 30 days" value={rate(summary.adherence.rate_30d)} />
                    <Stat label="Last 90 days" value={rate(summary.adherence.rate_90d)} />
                  </StatGroup>
                  {summary.adherence.by_medication.length > 0 && (
                    <dl className="ui-summary" aria-label="Last 30 days by medicine">
                      {summary.adherence.by_medication.map(m => (
                        <div key={m.medication_name} className="ui-summary__row">
                          <dt>{name(m.medication_name)}</dt>
                          <dd className="ui-tabular">{rate(m.rate_30d)} in the last 30 days</dd>
                        </div>
                      ))}
                    </dl>
                  )}
                </Stack>
              ) : (
                <EmptyState icon="inbox" title="No dose answers yet." />
              )}
            </Card>
            <Card title="Upcoming visits">
              {summary.upcoming_visits.length === 0 ? (
                <EmptyState icon="calendar" title="No approved visits coming up." />
              ) : (
                <ul className="ui-list" aria-label="Upcoming visits">
                  {summary.upcoming_visits.map((v, i) => (
                    <li key={i} className="ui-list__item">
                      <Stack gap={1}>
                        <span><strong>{name(v.visit_type)}</strong></span>
                        <span>{when(v)}</span>
                        <span><Badge tone={v.visit_date ? 'success' : 'neutral'} icon={v.visit_date ? true : 'clock'}>
                          {v.status === 'self_reported' ? 'Added by the patient' : 'Approved by the care team'}
                        </Badge></span>
                      </Stack>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </>
        )}
        {/* once the summary has loaded (or failed), so the card never sits under the loading placeholder and then
            jumps below the cards (layout shift) */}
        {canEnd && person && (summary || state === 'failed') && (
          <Card title="Stop seeing these reminders"
            description={`${person.first_name || 'This person'} can invite you again later if they want to.`}>
            <Button variant="secondary" onClick={() => setEnding(true)}>
              Stop seeing {person.first_name || 'this person'}’s reminders
            </Button>
          </Card>
        )}
      </Stack>
      <ConfirmDialog open={ending} title="Stop seeing these reminders?"
        message={`You will no longer see ${person?.first_name || 'this person'}’s reminders, dose rates or visits.`}
        confirmLabel="Stop seeing reminders" onConfirm={endAccess} onCancel={() => setEnding(false)} loading={endBusy} />
    </div>
  );
}
