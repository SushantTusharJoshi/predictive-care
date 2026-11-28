'use client';
import { useEffect, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api, isForbidden } from '../../lib/api';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';

// A patient's own record. Reads only GET /patients/me: the server maps the login to one patient, so no other
// patient is reachable from here. Dose answers go to the respond route for that same patient.
const ANSWERS = [
  { value: 'YES', label: 'Taken' },
  { value: 'NO', label: 'Not taken' },
  { value: 'SNOOZE', label: 'Remind me later' },
];

export default function PatientHome() {
  const [record, setRecord] = useState<any>(null);
  const [error, setError] = useState('');
  const [answers, setAnswers] = useState<Record<string, string>>({});

  useEffect(() => {
    api('/patients/me').then(setRecord).catch(err => setError(
      isForbidden(err) ? FORBIDDEN_TEXT : 'Your record is not available right now.'));
  }, []);

  if (error) return <Notice text={error} />;
  if (!record) return <div style={{ color: 'var(--tx3)' }}>Loading your record...</div>;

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
      <h2 data-testid="welcome" style={{ fontSize: 20, fontWeight: 600, marginBottom: 16 }}>
        {firstName ? `Welcome, ${firstName}` : 'Welcome'}
      </h2>
      <Section title="My details">
        <div style={{ display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 14 }}>
          <div><span style={{ color: 'var(--tx3)' }}>Name </span>{record.first_name} {record.last_name}</div>
          <div><span style={{ color: 'var(--tx3)' }}>MRN </span><span data-testid="own-mrn">{record.mrn}</span></div>
          {record.age != null && <div><span style={{ color: 'var(--tx3)' }}>Age </span>{record.age}</div>}
        </div>
      </Section>

      <Section title="Today's dose reminders">
        {meds.length === 0 && <div style={{ color: 'var(--tx3)' }}>No medications on file yet.</div>}
        {meds.map((m: any) => (
          <div key={m.medication_id || m.medication_name}
            style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap',
                     padding: '8px 0', borderBottom: '1px solid var(--border)' }}>
            <div>
              <div style={{ fontWeight: 600, textTransform: 'capitalize' }}>{pretty(m.medication_name)}</div>
              <div style={{ fontSize: 12, color: 'var(--tx3)' }}>
                {m.dosage} {m.frequency ? `· ${pretty(m.frequency)}` : ''}
                {m.reminder_time_1 ? ` · ${m.reminder_time_1}` : ''}{m.reminder_time_2 ? `, ${m.reminder_time_2}` : ''}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
              {ANSWERS.map(a => (
                <button key={a.value} className="btn btn-secondary" style={{ fontSize: 12, padding: '4px 10px' }}
                  aria-label={`${a.label}: ${pretty(m.medication_name)}`}
                  onClick={() => respond(m.medication_name, a.value, a.label)}>
                  {a.label}
                </button>
              ))}
              {answers[m.medication_name] && (
                <span role="status" style={{ fontSize: 12, color: 'var(--tx3)' }}>{answers[m.medication_name]}</span>
              )}
            </div>
          </div>
        ))}
      </Section>

      <Section title="My adherence">
        {summary.length === 0 ? <div style={{ color: 'var(--tx3)' }}>No adherence data yet.</div> : (
          <div style={{ width: '100%', height: 240 }} aria-label="Doses taken per medication, percent">
            <ResponsiveContainer>
              <BarChart data={summary}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis dataKey="name" tick={{ fill: '#9ca3af', fontSize: 12 }} />
                <YAxis domain={[0, 100]} unit="%" tick={{ fill: '#9ca3af', fontSize: 12 }} />
                <Tooltip />
                <Bar dataKey="pct" name="Doses taken" fill="#3b82f6" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        <ul style={{ marginTop: 8, fontSize: 13, listStyle: 'none', padding: 0 }}>
          {summary.map((s: any) => <li key={s.name}>{s.name}: {s.pct}% of doses taken</li>)}
        </ul>
      </Section>

      <Section title="My medications">
        <ul style={{ listStyle: 'none', padding: 0 }}>
          {(record.medications || []).map((m: any) => (
            <li key={m.medication_id || m.medication_name} style={{ padding: '4px 0', textTransform: 'capitalize' }}>
              {pretty(m.medication_name)} <span style={{ color: 'var(--tx3)' }}>{m.dosage} {pretty(m.frequency)}</span>
              {m.active === false && <span style={{ color: 'var(--tx3)' }}> (stopped)</span>}
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Upcoming visits">
        {visits.length === 0 ? <div style={{ color: 'var(--tx3)' }}>No visits scheduled.</div> : (
          <table style={{ width: '100%', fontSize: 13 }}>
            <thead><tr><th align="left">Visit</th><th align="left">Date</th><th align="left">Status</th></tr></thead>
            <tbody>
              {visits.map((v: any) => (
                <tr key={v.recommendation_id || `self-${v.visit_type}-${v.visit_date}`}>
                  <td style={{ textTransform: 'capitalize' }}>{pretty(v.visit_type)}</td>
                  <td>{v.visit_date || `Between ${v.window_start} and ${v.window_end}`}</td>
                  <td>{v.status === 'self_reported' ? 'Added at sign-up' : v.visit_date ? 'Booked' : v.status === 'pending' ? 'Awaiting approval' : 'Approved, date to be set'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </div>
  );
}
