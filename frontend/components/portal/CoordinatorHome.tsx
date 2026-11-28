'use client';
import { useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';

// Coordinator home: care-team patients with name, contact and upcoming visits only (GET /schedule/care-team,
// redacted server side to the contact_scheduling view). No diagnoses, medications or risk are requested.
// An approved visit gets its date with POST /schedule/{rec_id}/visit-date (permission schedule_visits).
export default function CoordinatorHome({ me }: { me: Me }) {
  const [rows, setRows] = useState<any[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api('/schedule/care-team').then(r => setRows(r.patients || []))
      .catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Your patient list is not available right now.'));
  }, []);

  if (error) return <Notice text={error} />;
  if (!rows) return <div style={{ color: 'var(--tx3)' }}>Loading...</div>;

  const canSchedule = can(me, 'schedule_visits');

  return (
    <Section title={`My care team (${rows.length} patients)`}>
      {rows.length === 0 && <div style={{ color: 'var(--tx3)' }}>No patients on your care team.</div>}
      {rows.length > 0 && (
        <table style={{ width: '100%', fontSize: 13 }}>
          <thead>
            <tr><th align="left">MRN</th><th align="left">Name</th><th align="left">Contact</th><th align="left">Upcoming visits</th></tr>
          </thead>
          <tbody>
            {rows.map(p => (
              <tr key={p.patient_id || p.mrn} style={{ borderBottom: '1px solid var(--border)', verticalAlign: 'top' }}>
                <td>{p.mrn}</td>
                <td>{p.first_name} {p.last_name}</td>
                <td>
                  <div>{p.email || '-'}</div>
                  <div style={{ color: 'var(--tx3)' }}>{[p.address_city, p.address_state, p.address_zip].filter(Boolean).join(', ')}</div>
                </td>
                <td>
                  {(p.upcoming_visits || []).length === 0 && <span style={{ color: 'var(--tx3)' }}>None</span>}
                  {(p.upcoming_visits || []).map((v: any) => (
                    <Visit key={v.recommendation_id || `self-${v.visit_type}-${v.visit_date}`} visit={v} mrn={p.mrn} canSchedule={canSchedule} />
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}

function Visit({ visit, mrn, canSchedule }: { visit: any; mrn: string; canSchedule: boolean }) {
  const [date, setDate] = useState(visit.visit_date || visit.window_start || '');
  const [booked, setBooked] = useState<string | null>(visit.visit_date || null);
  const [state, setState] = useState('');
  const approved = visit.status === 'approved' || visit.status === 'modified';

  async function book() {
    setState('Saving...');
    try {
      const res = await api(`/schedule/${encodeURIComponent(visit.recommendation_id)}/visit-date`, {
        method: 'POST', body: JSON.stringify({ visit_date: date }),
      });
      setBooked(res.visit_date);
      setState('Scheduled');
    } catch (err) {
      setState(isForbidden(err) ? 'Not allowed for your account' : 'Could not schedule');
    }
  }

  return (
    <div style={{ marginBottom: 6 }}>
      <div style={{ textTransform: 'capitalize' }}>
        {pretty(visit.visit_type)} <span style={{ color: 'var(--tx3)' }}>
          {visit.status === 'self_reported' ? '(added by the patient at sign-up)' : `(${visit.window_start} to ${visit.window_end})`}
        </span>
      </div>
      {!approved && <div style={{ color: 'var(--tx3)' }}>Awaiting clinician approval</div>}
      {approved && booked && <div>Booked for {booked}</div>}
      {approved && canSchedule && (
        <div style={{ display: 'flex', gap: 4, alignItems: 'center', marginTop: 2 }}>
          <input type="date" value={date} onChange={e => setDate(e.target.value)}
            aria-label={`Visit date for ${mrn}`} style={{ fontSize: 12 }} />
          <button className="btn btn-secondary" style={{ fontSize: 12, padding: '2px 8px' }} disabled={!date} onClick={book}>
            {booked ? 'Move' : 'Schedule'}
          </button>
          {state && <span role="status" style={{ fontSize: 12, color: 'var(--tx3)' }}>{state}</span>}
        </div>
      )}
    </div>
  );
}
