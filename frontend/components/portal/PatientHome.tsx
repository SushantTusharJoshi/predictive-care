'use client';
import { useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, isForbidden } from '../../lib/api';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';
import { Badge, Button, CHART, DataTable, EmptyState, Icon, Skeleton, useChartDrawIn, type Tone } from '../ui';

// A patient's own record. Reads only GET /patients/me: the server maps the login to one patient, so no other
// patient is reachable from here. Dose answers go to the respond route for that same patient.
const ANSWERS = [
  { value: 'YES', label: 'Taken', icon: 'check-circle' },
  { value: 'NO', label: 'Not taken', icon: 'x' },
  { value: 'SNOOZE', label: 'Remind me later', icon: 'clock' },
] as const;

// How each visit status reads, and the badge it gets.
function visitStatus(v: any): { text: string; tone: Tone; icon: boolean | 'clock' } {
  if (v.status === 'self_reported') return { text: 'Added at sign-up', tone: 'neutral', icon: false };
  if (v.visit_date) return { text: 'Booked', tone: 'success', icon: true };
  if (v.status === 'pending') return { text: 'Awaiting approval', tone: 'neutral', icon: 'clock' };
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
  const [error, setError] = useState('');
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const drawIn = useChartDrawIn();

  useEffect(() => {
    api('/patients/me').then(setRecord).catch(err => setError(
      isForbidden(err) ? FORBIDDEN_TEXT : 'Your record is not available right now.'));
  }, []);

  if (error) return <Notice text={error} />;
  if (!record) return <Skeleton label="Loading your record..." lines={4} height={20} />;

  const meds = (record.medications || []).filter((m: any) => m.active !== false);
  const summary = (record.adherence_summary || []).map((a: any) => ({
    name: pretty(a.medication_name), pct: a.adherence_pct,
  }));
  const visits = record.upcoming_visits || [];

  async function respond(medication: string, response: string, label: string) {
    setAnswers(a => ({ ...a, [medication]: 'Saving...' }));
    try {
      await api(`/patients/${encodeURIComponent(record.patient_id)}/respond`, {
        method: 'POST', body: JSON.stringify({ medication_name: medication, response }),
      });
      setAnswers(a => ({ ...a, [medication]: `Recorded: ${label}` }));
    } catch (err) {
      setAnswers(a => ({ ...a, [medication]: isForbidden(err) ? FORBIDDEN_TEXT : 'Could not save. Try again.' }));
    }
  }

  // the first name the person entered at sign-up (optional); shown only, never logged
  const firstName = (record.first_name || '').trim();

  return (
    <div>
      <h2 data-testid="welcome" className="ui-welcome">
        {firstName ? `Welcome, ${firstName}` : 'Welcome'}
      </h2>
      <Section title="My details">
        <dl className="ui-dl">
          <div><dt>Name</dt><dd>{record.first_name} {record.last_name}</dd></div>
          <div><dt>MRN</dt><dd data-testid="own-mrn" className="ui-tabular">{record.mrn}</dd></div>
          {record.age != null && <div><dt>Age</dt><dd>{record.age}</dd></div>}
        </dl>
      </Section>

      <Section title="Today's dose reminders">
        {meds.length === 0 && <EmptyState title="No medications on file yet." />}
        {meds.length > 0 && (
          <ul className="ui-list">
            {meds.map((m: any) => (
              <li key={m.medication_id || m.medication_name} className="ui-list__item ui-dose">
                <div>
                  <p className="ui-dose__name">{pretty(m.medication_name)}</p>
                  <p className="ui-dose__schedule">
                    <Icon name="clock" size={16} />
                    <span>
                      {m.dosage} {m.frequency ? `· ${pretty(m.frequency)}` : ''}
                      {m.reminder_time_1 ? ` · ${m.reminder_time_1}` : ''}{m.reminder_time_2 ? `, ${m.reminder_time_2}` : ''}
                    </span>
                  </p>
                  {answers[m.medication_name] && (
                    <span role="status" className="ui-dose__status">
                      <Badge tone={answerTone(answers[m.medication_name])}>{answers[m.medication_name]}</Badge>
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
                </div>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="My adherence">
        {summary.length === 0 ? <EmptyState title="No adherence data yet." /> : (
          <div className="ui-chart" style={{ height: 240 }} aria-label="Doses taken per medication, percent">
            <ResponsiveContainer>
              <BarChart data={summary} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke={CHART.grid} vertical={false} />
                <XAxis dataKey="name" tick={CHART.tick} stroke={CHART.grid} />
                <YAxis domain={[0, 100]} unit="%" tick={CHART.tick} stroke={CHART.grid} />
                <Tooltip {...CHART.tooltip} />
                <Bar dataKey="pct" name="Doses taken" fill={CHART.series[0]} radius={[4, 4, 0, 0]} maxBarSize={56}
                  {...drawIn} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        <ul className="ui-figures">
          {summary.map((s: any) => <li key={s.name}>{s.name}: {s.pct}% of doses taken</li>)}
        </ul>
      </Section>

      <Section title="My medications">
        <ul className="ui-list">
          {(record.medications || []).map((m: any) => (
            <li key={m.medication_id || m.medication_name} className="ui-list__item">
              <span className="ui-capitalize">{pretty(m.medication_name)}</span>{' '}
              <span className="ui-text-secondary">{m.dosage} {pretty(m.frequency)}</span>
              {m.active === false && <> <Badge>stopped</Badge></>}
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Upcoming visits">
        <DataTable caption="Upcoming visits" captionHidden rows={visits} emptyTitle="No visits scheduled."
          rowKey={(v: any) => v.recommendation_id || `self-${v.visit_type}-${v.visit_date}`}
          columns={[
            { key: 'visit', header: 'Visit', render: (v: any) => <span className="ui-capitalize">{pretty(v.visit_type)}</span> },
            { key: 'date', header: 'Date', render: (v: any) => v.visit_date || `Between ${v.window_start} and ${v.window_end}` },
            { key: 'status', header: 'Status', render: (v: any) => {
              const st = visitStatus(v);
              return <Badge tone={st.tone} icon={st.icon}>{st.text}</Badge>;
            } },
          ]} />
      </Section>
    </div>
  );
}
