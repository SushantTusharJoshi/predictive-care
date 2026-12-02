import { formatPercent } from './risk';

// What a care-team alert says, in one sentence (backend/app/routers/care_alerts.py shapes the fields per role).
export type Reason = { target: string; probability: number; rule: string; threshold?: number };
export type CareAlert = {
  id: number; kind: 'risk_change' | 'missed_doses'; severity: 'low' | 'moderate' | 'high'; route_role: string;
  immediate: boolean; created_at: string | null; acknowledged: boolean; patient_id?: string; mrn?: string | null;
  name?: string | null;
  details: { from_level?: string | null; to_level?: string; reasons?: Reason[]; medication?: string;
    missed_in_a_row?: number; first_missed?: string };
};

const TARGET: Record<string, string> = {
  er_visit_30d: 'ER visit, 30 days', care_need_30d: 'Care need, 30 days', care_need_90d: 'Care need, 90 days',
};
// One line for the alert; a field the role may not see (scores, the medication) is simply absent.
export function describe(a: CareAlert): string {
  if (a.kind === 'missed_doses') {
    const med = a.details.medication ? ` of ${a.details.medication}` : '';
    const since = a.details.first_missed ? ` since ${a.details.first_missed}` : '';
    return `${a.details.missed_in_a_row ?? 3} missed doses in a row${med}${since}: reach out to the patient`;
  }
  const from = a.details.from_level ? ` from ${a.details.from_level}` : '';
  const reasons = (a.details.reasons || []).map(r => r.rule === 'er_threshold'
    ? `${TARGET[r.target] || r.target} ${formatPercent(r.probability)}, at or above the model's threshold`
    : `${TARGET[r.target] || r.target} ${formatPercent(r.probability)}`);
  return `Risk level moved${from} to ${a.details.to_level ?? a.severity}${reasons.length ? `: ${reasons.join('; ')}` : ''}`;
}

