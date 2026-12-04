'use client';
import { useCallback, useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { AllergiesCard } from '../clinical/Allergies';
import { FORBIDDEN_TEXT, Notice, pretty } from './PortalPage';
import PatientPrescriptions from './PatientPrescriptions';
import CaregiverAccess from './CaregiverAccess';
import { Alert, Badge, Button, ButtonLink, Card, EmptyState, Field, Icon, Input, Skeleton, Stack, type Tone } from '../ui';

// A patient's own record. Reads only GET /patients/me: the server maps the login to one patient, so no other
// patient is reachable from here. Dose answers go to the respond route for that same patient.
// Written for older or stressed readers: plain words, one column, large targets (48 px, see .ui-patient).
const ANSWERS = [
  { value: 'YES', label: 'Taken', icon: 'check-circle' },
  { value: 'NO', label: 'Not taken', icon: 'x' },
  { value: 'SNOOZE', label: 'Remind me later', icon: 'clock' },
] as const;

const FREQUENCY: Record<string, string> = {
  once_daily: 'once a day',
  twice_daily: 'twice a day',
  three_times_daily: 'three times a day',
  four_times_daily: 'four times a day',
  weekly: 'once a week',
  as_needed: 'only when needed',
};

const VISIT_TYPE: Record<string, string> = {
  follow_up: 'Follow-up visit',
  primary_care: 'Visit with your primary care team',
  telehealth: 'Video or phone visit',
  telehealth_checkin: 'Video or phone check-in',
  urgent_clinic: 'Urgent clinic visit',
  urgent_care: 'Urgent care visit',
  pharmacist_med_review: 'Medicine review with a pharmacist',
  home_nurse_visit: 'Home visit from a nurse',
  specialist: 'Specialist visit',
  annual_physical: 'Yearly check-up',
  office_visit: 'Office visit',
  other: 'Other visit',
};

function sentenceCase(s: string): string {
  return s ? s[0].toUpperCase() + s.slice(1) : s;
}

// "500mg" reads "500 mg"
function dose(d: string | null | undefined): string {
  return (d || '').replace(/(\d)\s*(mg|mcg|g|ml|units?)\b/gi, '$1 $2').trim();
}

function frequency(f: string | null | undefined): string {
  return f ? FREQUENCY[f] || pretty(f) : '';
}

// "08:00" reads "8:00 AM", "20:00" reads "8:00 PM"
function clock(t: string): string {
  const m = /^(\d{1,2}):(\d{2})/.exec(t || '');
  if (!m) return t;
  const h = Number(m[1]);
  return `${h % 12 || 12}:${m[2]} ${h < 12 ? 'AM' : 'PM'}`;
}

// "2026-12-04" reads "Friday, December 4, 2026" (a calendar date, so no time zone shift)
function longDate(iso: string | null | undefined, weekday = true): string {
  if (!iso) return '';
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('en-US', {
    timeZone: 'UTC', year: 'numeric', month: 'long', day: 'numeric', ...(weekday ? { weekday: 'long' } : {}),
  });
}

function medName(m: { medication_name: string }): string {
  return sentenceCase(pretty(m.medication_name));
}

// How each visit status reads, and the badge it gets.
function visitStatus(v: any): { text: string; tone: Tone; icon: boolean | 'clock' } {
  if (v.status === 'self_reported') return { text: 'You added this at sign-up', tone: 'neutral', icon: false };
  if (v.visit_date) return { text: 'Booked', tone: 'success', icon: true };
  if (v.status === 'pending') return { text: 'Waiting for your care team', tone: 'neutral', icon: 'clock' };
  return { text: 'Approved, date to be set', tone: 'info', icon: true };
}

// The tone of a dose answer's status line: saving, recorded, or a problem.
function answerTone(text: string): Tone {
  if (text.startsWith('Recorded')) return 'success';
  if (text === 'Saving...') return 'neutral';
  return 'danger';
}

export default function PatientHome() {
  const [record, setRecord] = useState<any>(null);
  const [error, setError] = useState<'forbidden' | 'failed' | ''>('');
  const [answers, setAnswers] = useState<Record<string, string>>({});
  // FR-3.2.2: the optional free-text reason sent with a "Not taken" answer
  const [reasons, setReasons] = useState<Record<string, string>>({});

  const load = useCallback(() => {
    setError('');
    api('/patients/me').then(setRecord).catch(err => setError(isForbidden(err) ? 'forbidden' : 'failed'));
  }, []);

  useEffect(load, [load]);

  if (error === 'forbidden') return <Notice text={FORBIDDEN_TEXT} />;
  if (error) {
    return (
      <Alert tone="danger" title="Your record is not available right now."
        action={<Button icon="refresh" onClick={load}>Try again</Button>}>
        This is a problem on our side, not with your record. Try again in a moment.
      </Alert>
    );
  }
  if (!record) return <PatientHomeSkeleton />;

  const allMeds: any[] = record.medications || [];
  const meds = allMeds.filter(m => m.active !== false);
  const summary: any[] = record.adherence_summary || [];
  const visits: any[] = record.upcoming_visits || [];

  async function respond(medication: string, response: string, label: string) {
    setAnswers(a => ({ ...a, [medication]: 'Saving...' }));
    try {
      const reason = response === 'NO' ? (reasons[medication] || '').trim() : '';
      const res = await api(`/patients/${encodeURIComponent(record.patient_id)}/respond`, {
        method: 'POST', body: JSON.stringify({ medication_name: medication, response, ...(reason ? { reason } : {}) }),
      });
      setAnswers(a => ({ ...a, [medication]: res?.status === 'snoozed'
        // remind_at_time is in the same clock as the reminder times above (NOTIFY_TIMEZONE), never server UTC
        ? `Recorded: ${label}. We will remind you again in ${res.remind_in_minutes || 10} minutes`
          + `${res.remind_at_time ? `, at ${clock(res.remind_at_time)}` : ''}.`
        : `Recorded: ${label}` }));
      if (reason) setReasons(r => ({ ...r, [medication]: '' }));
      // goal 2: the taken and missed counts below update right after the answer (no loading flash)
      api('/patients/me').then(setRecord).catch(() => {});
    } catch (err) {
      setAnswers(a => ({ ...a, [medication]: isForbidden(err) ? FORBIDDEN_TEXT : 'Could not save. Try again.' }));
    }
  }

  // the first name the person entered at sign-up (optional); shown only, never logged
  const firstName = (record.first_name || '').trim();
  const fullName = `${record.first_name || ''} ${record.last_name || ''}`.trim();

  return (
    <div className="ui-patient">
      <Stack gap={6}>
        <div>
          <h2 data-testid="welcome" className="ui-welcome">
            {firstName ? `Welcome, ${firstName}` : 'Welcome'}
          </h2>
          <p className="ui-patient__lead">Your medicines, your visits and how you have been taking your doses.</p>
        </div>

        <Card title="My details">
          <dl className="ui-dl">
            {fullName && <div><dt>Name</dt><dd>{fullName}</dd></div>}
            <div><dt>Record number (MRN)</dt><dd data-testid="own-mrn" className="ui-tabular">{record.mrn}</dd></div>
            {record.age != null && <div><dt>Age</dt><dd className="ui-tabular">{record.age}</dd></div>}
          </dl>
        </Card>

        {'allergies' in record && (
          <AllergiesCard allergies={record.allergies} patientId={record.patient_id} audience="patient"
            // /patients/me answers patient logins only, and every patient may add their own (record_allergies);
            // marking an entry entered in error is for the care team
            canRecord canCorrect={false}
            onChanged={() => api('/patients/me').then(setRecord).catch(() => {})} />
        )}

        <Card title="Today's doses"
          description={meds.length > 0 ? 'Tell us when you take a dose. Your care team sees your answers.' : undefined}
          actions={meds.length > 0 ? <ButtonLink href="/notifications" icon="mail">Email reminders</ButtonLink> : undefined}>
          {meds.length === 0 ? (
            <EmptyState icon="pill" title="No medications on file yet."
              description="Medicines your care team adds will show here, with their reminder times."
              action={<ButtonLink href="/notifications" icon="mail">Choose email reminders</ButtonLink>} />
          ) : (
            <ul className="ui-list">
              {meds.map(m => {
                const times = [m.reminder_time_1, m.reminder_time_2].filter(Boolean).map(clock);
                const answer = answers[m.medication_name];
                return (
                  <li key={m.medication_id || m.medication_name} className="ui-list__item ui-dose">
                    <div className="ui-dose__text">
                      <h3 className="ui-dose__name">{medName(m)}</h3>
                      <p className="ui-dose__plan">
                        {[dose(m.dosage), frequency(m.frequency)].filter(Boolean).join(', ')}
                      </p>
                      <p className="ui-dose__schedule">
                        <Icon name="clock" size={18} />
                        <span>{times.length > 0 ? `Reminder at ${times.join(' and ')}`
                          : 'No reminder time set yet. Your care team can add one.'}</span>
                      </p>
                      {answer && (
                        <span role="status" className="ui-dose__status">
                          <Badge tone={answerTone(answer)}>{answer}</Badge>
                        </span>
                      )}
                    </div>
                    <div className="ui-dose__actions">
                      {ANSWERS.map(a => (
                        <Button key={a.value} variant="secondary" icon={a.icon}
                          aria-label={`${a.label}: ${pretty(m.medication_name)}`}
                          onClick={() => respond(m.medication_name, a.value, a.label)}>
                          {a.label}
                        </Button>
                      ))}
                      <Field label={`If you did not take ${pretty(m.medication_name)}, why?`} optional>
                        <Input type="text" maxLength={500} value={reasons[m.medication_name] || ''}
                          onChange={e => setReasons(r => ({ ...r, [m.medication_name]: e.target.value }))} />
                      </Field>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <PatientPrescriptions />

        <CaregiverAccess />

        <Card title="Upcoming visits">
          {visits.length === 0 ? (
            <EmptyState icon="calendar" title="No visits scheduled."
              description="When your care team suggests or books a visit, it shows here with its date."
              action={<ButtonLink href="/notifications" icon="mail">Get visit reminders by email</ButtonLink>} />
          ) : (
            <ul className="ui-list">
              {visits.map(v => {
                const st = visitStatus(v);
                return (
                  <li key={v.recommendation_id || `self-${v.visit_type}-${v.visit_date}`} className="ui-list__item ui-visit">
                    <h3 className="ui-visit__type">{VISIT_TYPE[v.visit_type] || sentenceCase(pretty(v.visit_type))}</h3>
                    <p className="ui-visit__when">
                      <Icon name="calendar" size={18} />
                      {v.visit_date
                        ? <time dateTime={v.visit_date}>{longDate(v.visit_date)}</time>
                        : <span>Some time between {longDate(v.window_start, false)} and {longDate(v.window_end, false)}</span>}
                    </p>
                    <Badge tone={st.tone} icon={st.icon}>{st.text}</Badge>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        <Card title="How you have been taking your medicines">
          {summary.length === 0 ? (
            <EmptyState icon="activity" title="No adherence data yet."
              description="After you answer a few dose reminders, this shows how often you took each medicine." />
          ) : (
            <ul className="ui-list">
              {summary.map(s => {
                const pct = Math.max(0, Math.min(100, Math.round(Number(s.adherence_pct) || 0)));
                return (
                  <li key={s.medication_name} className="ui-list__item ui-adherence">
                    <h3 className="ui-adherence__name">{medName(s)}</h3>
                    <p className="ui-adherence__figure ui-tabular">{pct}% of doses taken</p>
                    {s.total_events != null && (
                      <p className="ui-adherence__detail ui-tabular">
                        {`${s.taken_count ?? 0} taken, ${Math.max(0, s.total_events - (s.taken_count ?? 0))} not taken`}
                        {s.first_event ? ` since ${longDate(s.first_event, false)}` : ''}
                      </p>
                    )}
                    <div className="ui-adherence__track" aria-hidden="true">
                      <div className="ui-adherence__bar" style={{ width: `${pct}%` }} />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Card>

        {allMeds.length > 0 && (
          <Card title="All my medicines" description="Every medicine on your record, including ones you have stopped.">
            <dl className="ui-summary">
              {allMeds.map(m => (
                <div key={m.medication_id || m.medication_name} className="ui-summary__row">
                  <dt>{medName(m)}</dt>
                  <dd>
                    {[dose(m.dosage), frequency(m.frequency)].filter(Boolean).join(', ') || 'No dose on file'}
                    {m.active === false && <> <Badge>Stopped</Badge></>}
                  </dd>
                </div>
              ))}
            </dl>
          </Card>
        )}
      </Stack>
    </div>
  );
}

// Shaped like the page that is coming: the welcome line, then three cards.
function PatientHomeSkeleton() {
  return (
    <div className="ui-patient" role="status">
      <span className="sr-only">Loading your record...</span>
      <Stack gap={6}>
        <Skeleton width="40%" height={28} />
        {[3, 4, 2].map((lines, i) => (
          <div key={i} className="ui-card" aria-hidden="true">
            <Stack gap={3}>
              <Skeleton width="35%" height={24} />
              <Skeleton lines={lines} height={20} />
            </Stack>
          </div>
        ))}
      </Stack>
    </div>
  );
}
