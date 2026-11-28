'use client';
import { useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { can, type Me } from '../../lib/roles';
import { FORBIDDEN_TEXT, Notice, Section, pretty } from './PortalPage';

// Pharmacist home: per-medication inventory (GET /pharmacy/inventory, aggregates only), the patient list
// (pharmacy is shared, so every patient), and one patient's medications, adherence and refills from
// GET /patients/{id}, which the server redacts to the medication view. Refill problems are recorded with
// POST /patients/{id}/refill-flags (permission flag_refills).
const ISSUES = [
  { value: 'late_refill', label: 'Late refill' },
  { value: 'missed_pickup', label: 'Missed pickup' },
  { value: 'supply_gap', label: 'Supply gap' },
  { value: 'other', label: 'Other' },
];

function addDays(iso: string, days: number): string {
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime()) || !Number.isFinite(days)) return '-';
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export default function PharmacyHome({ me }: { me: Me }) {
  const [inventory, setInventory] = useState<any[] | null>(null);
  const [invError, setInvError] = useState('');
  const [patients, setPatients] = useState<any[] | null>(null);
  const [q, setQ] = useState('');
  const [selected, setSelected] = useState<any>(null);
  const [detailError, setDetailError] = useState('');

  useEffect(() => {
    api('/pharmacy/inventory').then(r => setInventory(r.medications || []))
      .catch(err => setInvError(isForbidden(err) ? FORBIDDEN_TEXT : 'Inventory is not available right now.'));
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      const params = new URLSearchParams({ q, page_size: '50', sort_by: 'last_name', sort_dir: 'asc' });
      api(`/patients?${params}`).then(r => setPatients(r.patients || [])).catch(() => setPatients([]));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);

  async function open(id: string) {
    setDetailError('');
    setSelected({ loading: true });
    try {
      setSelected(await api(`/patients/${encodeURIComponent(id)}`));
    } catch (err) {
      setSelected(null);
      setDetailError(isForbidden(err) ? FORBIDDEN_TEXT : 'This patient could not be loaded.');
    }
  }

  return (
    <div>
      <Section title="Inventory (last 90 days of refills)">
        {invError && <Notice text={invError} />}
        {!invError && !inventory && <div style={{ color: 'var(--tx3)' }}>Loading...</div>}
        {inventory && (
          <table style={{ width: '100%', fontSize: 13 }}>
            <thead>
              <tr>
                <th align="left">Medication</th><th align="right">Patients on it</th>
                <th align="right">Refills</th><th align="right">Late refills</th><th align="right">Avg supply days</th>
              </tr>
            </thead>
            <tbody>
              {inventory.map(m => (
                <tr key={m.medication_name} style={{ borderBottom: '1px solid var(--border)' }}>
                  <td style={{ textTransform: 'capitalize' }}>{pretty(m.medication_name)}</td>
                  <td align="right">{m.active_patients}</td>
                  <td align="right">{m.refills_90d}</td>
                  <td align="right" style={{ color: m.late_refills_90d > 0 ? 'var(--orange)' : undefined }}>{m.late_refills_90d}</td>
                  <td align="right">{m.avg_supply_days ?? '-'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 1fr) 2fr', gap: 16 }}>
        <Section title="Patients">
          <label htmlFor="pharmacy-search" className="sr-only">Search patients by name or MRN</label>
          <input id="pharmacy-search" placeholder="Search by name or MRN" value={q} onChange={e => setQ(e.target.value)}
            style={{ width: '100%', marginBottom: 8 }} />
          {!patients && <div style={{ color: 'var(--tx3)' }}>Loading...</div>}
          <ul style={{ listStyle: 'none', padding: 0, maxHeight: 420, overflowY: 'auto' }}>
            {(patients || []).map(p => (
              <li key={p.patient_id}>
                <button className="nav-link" style={{ width: '100%', textAlign: 'left' }} onClick={() => open(p.patient_id)}>
                  {p.mrn} · {p.first_name} {p.last_name}
                </button>
              </li>
            ))}
          </ul>
        </Section>

        <Section title="Medications and adherence">
          {detailError && <Notice text={detailError} />}
          {!selected && !detailError && <div style={{ color: 'var(--tx3)' }}>Pick a patient.</div>}
          {selected?.loading && <div style={{ color: 'var(--tx3)' }}>Loading...</div>}
          {selected && !selected.loading && <PatientMeds patient={selected} canFlag={can(me, 'flag_refills')} />}
        </Section>
      </div>
    </div>
  );
}

function PatientMeds({ patient, canFlag }: { patient: any; canFlag: boolean }) {
  const adherence: Record<string, number> = {};
  (patient.adherence_summary || []).forEach((a: any) => { adherence[a.medication_name] = a.adherence_pct; });
  const lastRefill: Record<string, any> = {};
  (patient.refills || []).forEach((r: any) => {
    if (!lastRefill[r.medication_name] || r.refill_date > lastRefill[r.medication_name].refill_date) lastRefill[r.medication_name] = r;
  });

  return (
    <div>
      <div style={{ marginBottom: 12, fontSize: 14 }}>
        <strong>{patient.first_name} {patient.last_name}</strong>
        <span style={{ color: 'var(--tx3)' }}> · MRN {patient.mrn} · {patient.age}y</span>
      </div>
      <table style={{ width: '100%', fontSize: 13 }}>
        <thead>
          <tr>
            <th align="left">Medication</th><th align="right">Adherence</th><th align="left">Last refill</th>
            <th align="left">Next due</th><th align="left">Late</th>{canFlag && <th align="left">Flag</th>}
          </tr>
        </thead>
        <tbody>
          {(patient.medications || []).map((m: any) => {
            const r = lastRefill[m.medication_name];
            const late = r && r.actual_gap_days != null && r.expected_gap_days != null && r.actual_gap_days > r.expected_gap_days;
            return (
              <tr key={m.medication_id || m.medication_name} style={{ borderBottom: '1px solid var(--border)' }}>
                <td style={{ textTransform: 'capitalize' }}>{pretty(m.medication_name)}{m.active === false ? ' (stopped)' : ''}</td>
                <td align="right">{adherence[m.medication_name] != null ? `${adherence[m.medication_name]}%` : '-'}</td>
                <td>{r ? r.refill_date : '-'}</td>
                <td>{r ? addDays(r.refill_date, Number(r.supply_days)) : '-'}</td>
                <td style={{ color: late ? 'var(--orange)' : undefined }}>{r ? (late ? 'Yes' : 'No') : '-'}</td>
                {canFlag && <td><FlagRefill patientId={patient.patient_id} medication={m.medication_name} /></td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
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
      setState(isForbidden(err) ? 'Not allowed for your account' : 'Could not flag');
    }
  }

  if (state === 'Flagged') return <span role="status" style={{ color: 'var(--green)', fontSize: 12 }}>Flagged</span>;
  return (
    <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
      <select aria-label={`Refill issue for ${pretty(medication)}`} value={issue} onChange={e => setIssue(e.target.value)}
        style={{ fontSize: 12 }}>
        {ISSUES.map(i => <option key={i.value} value={i.value}>{i.label}</option>)}
      </select>
      <button className="btn btn-secondary" style={{ fontSize: 12, padding: '2px 8px' }} onClick={submit}
        aria-label={`Flag refill issue for ${pretty(medication)}`}>Flag</button>
      {state && <span role="status" style={{ fontSize: 12, color: 'var(--tx3)' }}>{state}</span>}
    </div>
  );
}
