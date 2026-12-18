// Risk display for the patient list and Alerts page. Scores are 0-1 model probabilities.
// A target whose calibrated flag is explicitly false has a score that only orders
// patients, so it is shown as a rank, not a percent. A missing flag means calibrated.

export type RiskScores = Record<string, number> | null | undefined;
export type RiskCalibrated = Record<string, boolean | null> | null | undefined;

export const NO_RISK = '-';

// The live model targets (backend app.ml.drift.LABEL_WINDOW_DAYS). A model trained with TRAIN_HORIZON_TARGETS also
// scores 7 and 14-day targets: the risk card shows them for review, but follow-ups, ratings, overrides and the lists'
// top risk use these three only, as the API does.
export const LIVE_TARGETS = ['er_visit_30d', 'care_need_30d', 'care_need_90d'];

export function isLiveTarget(target: string): boolean {
  return LIVE_TARGETS.includes(target);
}

export function formatPercent(prob: number | null | undefined): string {
  if (prob === null || prob === undefined || !Number.isFinite(Number(prob))) return NO_RISK;
  return `${(Number(prob) * 100).toFixed(1)}%`;
}

export function isUncalibrated(calibrated: RiskCalibrated, target: string): boolean {
  return !!calibrated && calibrated[target] === false;
}

// Highest-scoring target for one patient, or null when there are no scores.
export function topRisk(scores: RiskScores): { target: string; prob: number } | null {
  if (!scores) return null;
  const entries = Object.entries(scores).filter(([, v]) => Number.isFinite(Number(v)));
  if (entries.length === 0) return null;
  const [target, prob] = entries.reduce((a, b) => (Number(b[1]) > Number(a[1]) ? b : a));
  return { target, prob: Number(prob) };
}

// 1-based rank of prob among all values (highest = 1).
export function rankOf(prob: number, all: number[]): number {
  return all.filter(v => v > prob).length + 1;
}

export function rankLabel(rank: number, total: number): string {
  return `Rank ${rank} of ${total}`;
}

// The level for a calibrated probability, with the same bands as backend/app/services/risk_bands.py (risk_label() in
// narratives.py and the approvals queue use them too): above 0.7 high, above 0.4 moderate, otherwise low.
export function levelFor(prob: number | null | undefined): 'low' | 'moderate' | 'high' | null {
  if (prob === null || prob === undefined || !Number.isFinite(Number(prob))) return null;
  const p = Number(prob);
  return p > 0.7 ? 'high' : p > 0.4 ? 'moderate' : 'low';
}
