'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { api, isForbidden } from '../../lib/api';
import { formatPercent, topRisk } from '../../lib/risk';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';

// Nurse and physician home: the caller's care-team patients (the server limits GET /patients to the care team).
// The list route returns model risk to the admin only, so a physician loads one patient's risk on request from
// GET /patients/{id}, which carries predictions for roles with view_predictions. Nurses get no risk column.
export default function CareTeamHome({ me }: { me: Me }) {
  const [rows, setRows] = useState<any[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState('');
  const [risk, setRisk] = useState<Record<string, string>>({});
  const showRisk = can(me, 'view_predictions');

  useEffect(() => {
    api('/patients?page_size=100&sort_by=last_name&sort_dir=asc')
      .then(r => { setRows(r.patients || []); setTotal(r.total || 0); })
      .catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Your patient list is not available right now.'));
  }, []);

  async function loadRisk(id: string) {
    setRisk(r => ({ ...r, [id]: '...' }));
    try {
      const detail = await api(`/patients/${encodeURIComponent(id)}`);
      const preds = detail.predictions || {};
      const scores: Record<string, number> = {};
      Object.entries(preds).forEach(([k, v]: [string, any]) => {
        if (v && typeof v === 'object' && Number.isFinite(Number(v.probability))) scores[k] = Number(v.probability);
      });
      const top = topRisk(scores);
      // an uncalibrated score only orders patients, so it is shown as a percentile, not a percent
      const t = top && preds[top.target];
      const value = !top ? 'No prediction'
        : t.calibrated === false ? `Percentile ${t.percentile ?? '-'} ${pretty(top.target)}`
          : `${formatPercent(top.prob)} ${pretty(top.target)}`;
      setRisk(r => ({ ...r, [id]: value }));
    } catch (err) {
      setRisk(r => ({ ...r, [id]: isForbidden(err) ? 'Not available' : 'Failed' }));
    }
  }

  return (
    <div>
      <div style={{ display: 'flex', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        <Link href="/approvals" className="btn btn-primary" style={{ textDecoration: 'none' }}>Open the Approvals queue</Link>
      </div>
      <Section title={`My care team${rows ? ` (${total} patients)` : ''}`}>
        {error && <Notice text={error} />}
        {!error && !rows && <div style={{ color: 'var(--tx3)' }}>Loading...</div>}
        {rows && rows.length === 0 && <div style={{ color: 'var(--tx3)' }}>No patients on your care team.</div>}
        {rows && rows.length > 0 && (
          <table style={{ width: '100%', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">MRN</th><th align="left">Name</th><th align="left">Age</th>
                <th align="left">Adherence</th>{showRisk && <th align="left">Top risk</th>}<th />
              </tr>
            </thead>
            <tbody>
              {rows.map(p => (
                <tr key={p.patient_id || p.mrn} style={{ borderBottom: '1px solid var(--border)' }}>
                  <td>{p.mrn}</td>
                  <td>{p.first_name} {p.last_name}</td>
                  <td>{p.age}</td>
                  <td style={{ textTransform: 'capitalize' }}>{p.adherence_archetype || '-'}</td>
                  {showRisk && (
                    <td>
                      {risk[p.patient_id] || (
                        <button className="btn btn-secondary" style={{ fontSize: 12, padding: '2px 8px' }}
                          aria-label={`Show risk for ${p.mrn}`} onClick={() => loadRisk(p.patient_id)}>Show</button>
                      )}
                    </td>
                  )}
                  <td><Link href={`/patient/${p.patient_id}`} style={{ color: 'var(--accent)' }}>Open</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </div>
  );
}
