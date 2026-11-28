'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { api, isForbidden } from '../../lib/api';
import { formatPercent, isUncalibrated, topRisk } from '../../lib/risk';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';

// Admin home, de-identified: counts from GET /stats and risk by MRN from GET /patients (the server already
// strips names and ids for the admin). As a second guard this screen copies only the MRN and the risk fields
// out of each row, so a name can never render here even if a response carried one.
export type AdminRow = { mrn: string; risk_scores: Record<string, number> | null; risk_calibrated: Record<string, boolean | null> | null };

export function deidentify(rows: any[]): AdminRow[] {
  return (rows || []).map(r => ({
    mrn: String(r?.mrn ?? ''), risk_scores: r?.risk_scores ?? null, risk_calibrated: r?.risk_calibrated ?? null,
  }));
}

const BUCKETS = [
  { label: 'Under 20%', min: 0, max: 0.2 },
  { label: '20 to 40%', min: 0.2, max: 0.4 },
  { label: '40 to 60%', min: 0.4, max: 0.6 },
  { label: '60 to 80%', min: 0.6, max: 0.8 },
  { label: '80% and over', min: 0.8, max: 1.01 },
];

export default function AdminHome({ me }: { me: Me }) {
  const [stats, setStats] = useState<any>(null);
  const [rows, setRows] = useState<AdminRow[] | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    api('/stats').then(setStats).catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Counts are not available right now.'));
    api('/patients?page_size=200&sort_by=age&sort_dir=desc')
      .then(r => setRows(deidentify(r.patients)))
      .catch(err => setError(isForbidden(err) ? FORBIDDEN_TEXT : 'Risk data is not available right now.'));
  }, []);

  const targets = Array.from(new Set((rows || []).flatMap(r => Object.keys(r.risk_scores || {})))).sort();
  const ranked = (rows || [])
    .map(r => ({ ...r, top: topRisk(r.risk_scores) }))
    .filter(r => r.top)
    .sort((a, b) => b.top!.prob - a.top!.prob)
    .slice(0, 10);

  return (
    <div>
      <div style={{ display: 'flex', gap: 12, marginBottom: 16, flexWrap: 'wrap' }}>
        {can(me, 'view_audit') && <Link href="/admin?tab=audit" className="btn btn-secondary" style={{ textDecoration: 'none' }}>Audit log</Link>}
        {can(me, 'view_oversight') && <Link href="/oversight" className="btn btn-primary" style={{ textDecoration: 'none' }}>Oversight</Link>}
      </div>
      {error && <Notice text={error} />}

      {stats && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 16, marginBottom: 16 }}>
          <Stat label="Patients" value={stats.total_patients} />
          <Stat label="Average age" value={stats.avg_age} />
          <Stat label="ER visits (30 days)" value={stats.er_visits_30d} />
          <Stat label="Pending approvals" value={stats.pending_recommendations} />
        </div>
      )}
      {stats?.by_archetype && (
        <Section title="Adherence groups">
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
            {Object.entries(stats.by_archetype).map(([k, v]: [string, any]) => (
              <div key={k}><span style={{ color: 'var(--tx3)', textTransform: 'capitalize' }}>{k}</span> {v}</div>
            ))}
          </div>
        </Section>
      )}

      <Section title={`Risk distribution${rows ? ` (${rows.length} patients, MRN only)` : ''}`}>
        {!rows && !error && <div style={{ color: 'var(--tx3)' }}>Loading...</div>}
        {rows && targets.length === 0 && <div style={{ color: 'var(--tx3)' }}>No model scores (models not loaded).</div>}
        {targets.length > 0 && (
          <table style={{ width: '100%', fontSize: 13, marginBottom: 16 }}>
            <thead><tr><th align="left">Target</th>{BUCKETS.map(b => <th key={b.label} align="right">{b.label}</th>)}</tr></thead>
            <tbody>
              {targets.map(t => {
                const uncal = (rows || []).some(r => isUncalibrated(r.risk_calibrated, t));
                return (
                  <tr key={t}>
                    <td style={{ textTransform: 'capitalize' }}>{pretty(t)}{uncal ? ' (uncalibrated: orders patients only)' : ''}</td>
                    {BUCKETS.map(b => (
                      <td key={b.label} align="right">
                        {(rows || []).filter(r => {
                          const v = r.risk_scores?.[t];
                          return v != null && v >= b.min && v < b.max;
                        }).length}
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        {ranked.length > 0 && (
          <>
            <h3 style={{ fontSize: 14, fontWeight: 600, marginBottom: 8 }}>Highest risk</h3>
            <table style={{ width: '100%', fontSize: 13 }} data-testid="admin-risk-table">
              <thead><tr><th align="left">MRN</th><th align="left">Target</th><th align="right">Score</th></tr></thead>
              <tbody>
                {ranked.map(r => (
                  <tr key={r.mrn}>
                    <td>{r.mrn}</td>
                    <td style={{ textTransform: 'capitalize' }}>{pretty(r.top!.target)}</td>
                    <td align="right">{isUncalibrated(r.risk_calibrated, r.top!.target) ? 'Uncalibrated' : formatPercent(r.top!.prob)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Section>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: any }) {
  return (
    <div className="card" style={{ textAlign: 'center' }}>
      <div style={{ fontSize: 13, color: 'var(--tx3)', marginBottom: 4 }}>{label}</div>
      <div style={{ fontSize: 24, fontWeight: 700 }}>{value ?? '-'}</div>
    </div>
  );
}
