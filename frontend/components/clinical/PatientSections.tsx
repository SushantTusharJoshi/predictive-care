'use client';
import { useState, type ReactNode } from 'react';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { api } from '../../lib/api';
import { isLiveTarget } from '../../lib/risk';
import {
  Alert, Badge, Button, CHART, Card, DataTable, EmptyState, Grid, RiskBadge, Skeleton, Stack, Stat, StatGroup,
  useChartDrawIn, NOT_ENOUGH_DATA, type Column, type IconName, type Tone,
} from '../ui';
import { featureLabel, formatDate, formatTime, num, pretty, sentence, sexLabel, targetLabel, withUnit } from './format';
import { FairnessNote } from './FairnessNote';
import { NextConditions } from './NextConditions';
import { OverridePrediction, RatePrediction } from './PredictionReview';
import { isSimulated, SimulatedBadge } from './Simulated';
import { SuggestFollowUp } from './SuggestFollowUp';

export type Lazy = { status: 'idle' | 'loading' | 'error' } | { status: 'ok'; data: any };

// The loading and failed states every lazily loaded tab shares; `children` renders the loaded data.
function LazyState({ lazy, what, onRetry, children }:
  { lazy: Lazy; what: string; onRetry: () => void; children: (data: any) => ReactNode }) {
  if (lazy.status === 'error') {
    return (
      <Alert tone="danger" title={`The ${what} could not be loaded.`}
        action={<Button icon="refresh" onClick={onRetry}>Try again</Button>}>
        Check your connection, then try again.
      </Alert>
    );
  }
  if (lazy.status !== 'ok') return <Skeleton label={`Loading the ${what}`} lines={5} height={24} />;
  return <>{children(lazy.data)}</>;
}

// A one-series line chart with a labelled y-axis that starts at zero.
function TrendChart({ data, x, y, name, unit, max, label }:
  { data: any[]; x: string; y: string; name: string; unit: string; max?: number; label: string }) {
  const drawIn = useChartDrawIn();
  return (
    <div className="ui-chart" style={{ height: 240 }} role="img" aria-label={label}>
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke={CHART.grid} vertical={false} />
          <XAxis dataKey={x} tick={CHART.tick} stroke={CHART.grid} minTickGap={24} />
          <YAxis domain={[0, max ?? 'auto']} unit={unit === '%' ? '%' : undefined} tick={CHART.tick} stroke={CHART.grid}
            width={56} />
          <Tooltip {...CHART.tooltip} cursor={{ stroke: CHART.grid }}
            formatter={(v: any) => [`${num(v, 1)}${unit === '%' ? '%' : ` ${unit}`}`, name]} />
          <Line type="monotone" dataKey={y} name={name} stroke={CHART.series[0]} strokeWidth={2} dot={false} {...drawIn} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

// ---- Overview ----

export function OverviewSection({ patient }: { patient: any }) {
  const sdoh: string[] = patient.sdoh_risk_factors || [];
  return (
    <Stack gap={6}>
      <Card title="Summary">
        <dl className="ui-dl">
          {'bmi' in patient && <div><dt>BMI</dt><dd className="ui-tabular">{withUnit(patient.bmi, 'kg/m²', 1)}</dd></div>}
          {'insurance_type' in patient && <div><dt>Insurance</dt><dd>{sentence(patient.insurance_type) || '-'}</dd></div>}
          {'race' in patient && <div><dt>Race</dt><dd>{sentence(patient.race) || '-'}</dd></div>}
          {'adherence_archetype' in patient && (
            <div><dt>Adherence group</dt><dd>{sentence(patient.adherence_archetype) || '-'}</dd></div>
          )}
          {'sdoh_risk_factors' in patient && (
            <div><dt>Social risk factors</dt><dd>{sdoh.length ? sdoh.map(sentence).join(', ') : 'None recorded'}</dd></div>
          )}
        </dl>
      </Card>

      {'diagnoses' in patient && (
        <DataTable caption="Diagnoses" rows={patient.diagnoses || []} rowKey={(d: any) => d.diagnosis_id}
          maxHeight={null} emptyTitle="No diagnoses recorded for this patient." columns={[
            { key: 'condition', header: 'Condition', rowHeader: true, minWidth: 160, render: (d: any) => sentence(d.condition) },
            { key: 'icd10_code', header: 'ICD-10', render: (d: any) => d.icd10_code || '-' },
            { key: 'severity', header: 'Severity', render: (d: any) => sentence(d.severity) || '-' },
            { key: 'status', header: 'Status', render: (d: any) => sentence(d.status) || '-' },
            { key: 'onset_date', header: 'Onset', minWidth: 128, render: (d: any) => formatDate(d.onset_date) },
          ]} />
      )}

      {'medications' in patient && (
        <DataTable caption="Medications" rows={patient.medications || []} rowKey={(m: any) => m.medication_id}
          maxHeight={null} emptyTitle="No medications on file for this patient." columns={[
            { key: 'medication_name', header: 'Medication', rowHeader: true, render: (m: any) => sentence(m.medication_name) },
            { key: 'dosage', header: 'Dose', minWidth: 96, render: (m: any) => m.dosage || '-' },
            { key: 'frequency', header: 'How often', minWidth: 128, render: (m: any) => sentence(m.frequency) || '-' },
            { key: 'active', header: 'Status', render: (m: any) => (m.active === false ? 'Stopped' : 'Active') },
          ]} />
      )}

      {'encounters' in patient && (
        <DataTable caption="Recent encounters (latest 8)" rows={(patient.encounters || []).slice(0, 8)}
          rowKey={(e: any) => e.encounter_id} maxHeight={null} emptyTitle="No encounters on file for this patient."
          columns={[
            { key: 'encounter_date', header: 'Date', rowHeader: true, minWidth: 128, render: (e: any) => (
              <>{formatDate(e.encounter_date)}{isSimulated(e) && <> <SimulatedBadge /></>}</>
            ) },
            { key: 'encounter_type', header: 'Type', render: (e: any) => sentence(e.encounter_type) || '-' },
            { key: 'chief_complaint', header: 'Reason', render: (e: any) => sentence(e.chief_complaint) || '-' },
          ]} />
      )}
    </Stack>
  );
}

// ---- Risk predictions ----

function ModelRisk({ info }: { info: any }) {
  if (info.calibrated === false) {
    // an uncalibrated score only orders patients, so it is described by rank, not as a probability
    return (
      <Badge tone="neutral" icon="info">
        {sentence(info.risk_label) || 'Not ranked'}
        {info.percentile != null && <span className="ui-badge__value"> (percentile {num(info.percentile)})</span>}
      </Badge>
    );
  }
  const pct = Number.isFinite(Number(info.probability)) ? `${(Number(info.probability) * 100).toFixed(1)}%` : undefined;
  return <RiskBadge level={info.risk_level} value={pct} />;
}

// FR-3.4.4: the top 5 factors in plain words with their percent contribution, from the API's `explanation`
// (app/ml/explain.py). An older response without it falls back to the raw SHAP rows. Each factor is named in the
// narrative's words (`narrative_label`, the same source as the template narrative), then `label`.
const factorName = (f: any) => f.narrative_label || f.label || featureLabel(f.feature);
function Factors({ name, features, explanation }: { name: string; features: any[]; explanation?: any }) {
  const factors: any[] | null = Array.isArray(explanation?.factors) ? explanation.factors : null;
  const top = factors ?? features.slice(0, 5);
  const max = Math.max(...top.map(f => Math.abs(Number(f.shap_value) || 0)), 1e-9);
  const columns: Column<any>[] = [
    { key: 'feature', header: 'Factor', rowHeader: true, minWidth: 160, render: factorName },
    { key: 'effect', header: 'Effect', minWidth: 120, render: f => (Number(f.shap_value) > 0 ? 'Raises risk' : 'Lowers risk') },
    ...(factors ? [{ key: 'pct', header: 'Share', numeric: true, render: (f: any) => `${num(f.contribution_pct)}%` }] : []),
    { key: 'shap', header: factors ? 'SHAP value' : 'Contribution', numeric: true,
      render: f => `${Number(f.shap_value) > 0 ? '+' : ''}${num(f.shap_value, 3)}` },
    { key: 'bar', header: <span className="sr-only">Size of the effect</span>, minWidth: 120, render: f => {
      const v = Number(f.shap_value) || 0;
      return (
        <div className="cl-effect" aria-hidden="true">
          <span className={`cl-effect__bar cl-effect__bar--${v > 0 ? 'up' : 'down'}`}
            style={{ width: `${(Math.abs(v) / max) * 50}%` }} />
        </div>
      );
    } },
  ];
  const caption = factors
    ? `Top ${factors.length} factors behind the ${targetLabel(name)} score (share of their combined SHAP effect)`
    : `What moved the ${targetLabel(name)} score (SHAP values)`;
  return (
    <Stack gap={2}>
      <DataTable caption={caption} rows={top} rowKey={f => f.feature} maxHeight={null} columns={columns}
        emptyTitle="No factor breakdown for this score." />
      {factors && (
        <p className="cl-source">
          {factors.length > 0
            ? `${factors.map(f => `${factorName(f)} (${num(f.contribution_pct)}%)`).join(', ')}. `
            : ''}
          Shares add up to 100% across these factors, which carry {num(explanation.top5_share_of_all_pct, 1)}% of the
          model's total SHAP effect for this patient. SHAP shows what moved the score, not what causes the outcome.
        </p>
      )}
    </Stack>
  );
}

export function PredictionsSection({ patient, loadedAt, narrative, onNarrative, canExplain, canSuggest, canReview = false,
  onRetry }:
  { patient: any; loadedAt: Date | null; narrative: any; onNarrative: (t: string) => void; canExplain: boolean;
    canSuggest: boolean; canReview?: boolean; onRetry: () => void }) {
  const preds = patient.predictions || {};
  const [queued, setQueued] = useState<{ ok: boolean; text: string } | null>(null);
  const [queueing, setQueueing] = useState(false);
  // only a patient who fails the backend's per-patient data sufficiency rule
  if (preds.status === 'insufficient_data') {
    return (
      <EmptyState icon="help-circle" title={NOT_ENOUGH_DATA}
        description={preds.reason || 'This patient does not have enough history to score yet.'} />
    );
  }
  if (preds.error) {
    return (
      <Alert tone="danger" title="Risk predictions are not available right now."
        action={<Button icon="refresh" onClick={onRetry}>Try again</Button>}>
        {preds.error}
      </Alert>
    );
  }

  // PC-F5: suggest a follow-up; it waits on the Approvals page for a clinician
  const queueFollowUp = async () => {
    setQueueing(true);
    try {
      await api(`/patients/${patient.patient_id}/schedule-recommendation`, { method: 'POST' });
      setQueued({ ok: true, text: 'Follow-up queued for clinician approval. It is on the Approvals page.' });
    } catch {
      setQueued({ ok: false, text: 'The follow-up was not queued. Try again.' });
    } finally {
      setQueueing(false);
    }
  };

  const entries = Object.entries(preds).filter(([, info]) => info && typeof info === 'object') as [string, any][];
  return (
    <Stack gap={6}>
      <p className="ui-text-secondary">
        Scored by the risk models when this record loaded{loadedAt ? `, at ${formatTime(loadedAt)}` : ''}. A score
        supports clinical judgement; it does not replace it.
      </p>
      {canSuggest && (
        <Stack gap={3}>
          <div><Button variant="primary" icon="calendar" loading={queueing} loadingText="Queueing" onClick={queueFollowUp}>
            Suggest a follow-up visit
          </Button></div>
          {queued && <Alert tone={queued.ok ? 'success' : 'danger'}>{queued.text}</Alert>}
        </Stack>
      )}
      <Grid min="lg" gap={6}>
        {entries.map(([name, info]) => (
          <Card key={name} title={targetLabel(name)} titleAs="h2" actions={<ModelRisk info={info} />}>
            <Stack gap={4}>
              {info.error ? <Alert tone="warning" role={null}>This score is not available: {info.error}</Alert> : (
                <dl className="ui-dl">
                  {/* FR-3.1.3: outcome rate of held-out patients with similar scores (backend/app/ml/intervals.py) */}
                  {info.interval && info.interval.available === true && (
                    <div><dt>Patients with similar scores</dt><dd className="ui-tabular">
                      {(Number(info.interval.observed_rate) * 100).toFixed(0)}% had the outcome (95%:{' '}
                      {(Number(info.interval.low) * 100).toFixed(0)}-{(Number(info.interval.high) * 100).toFixed(0)}%,
                      n={num(info.interval.n)})
                    </dd></div>
                  )}
                  {info.interval && info.interval.available === false && info.calibrated !== false && (
                    <div><dt>Patients with similar scores</dt><dd>{sentence(info.interval.reason)}</dd></div>
                  )}
                  {/* FR-3.1.3 calibrated range p0 to p1, inductive Venn-Abers (backend/app/ml/venn_abers.py) */}
                  {info.calibrated_range && info.calibrated_range.available === true && (
                    <div><dt>Calibrated range</dt><dd className="ui-tabular">
                      {(Number(info.calibrated_range.p0) * 100).toFixed(1)} to{' '}
                      {(Number(info.calibrated_range.p1) * 100).toFixed(1)}%
                      <span className="ui-text-secondary"> (from the calibration data; the risk above comes from the
                        model&apos;s own calibrator and can sit outside this range)</span>
                    </dd></div>
                  )}
                  {info.calibrated_range && info.calibrated_range.available === false && info.calibrated !== false && (
                    <div><dt>Calibrated range</dt><dd>{sentence(info.calibrated_range.reason)}</dd></div>
                  )}
                  {info.threshold != null && (
                    <div><dt>Flag threshold</dt><dd className="ui-tabular">{(Number(info.threshold) * 100).toFixed(1)}%</dd></div>
                  )}
                  {info.flagged != null && <div><dt>Above threshold</dt><dd>{info.flagged ? 'Yes' : 'No'}</dd></div>}
                  {info.model_version && <div><dt>Model version</dt><dd>{info.model_version}</dd></div>}
                </dl>
              )}
              {!isLiveTarget(name) && (
                <p className="cl-source">
                  A shorter-horizon score, for review only. Follow-ups, ratings and overrides use the 30 and 90-day
                  scores.
                </p>
              )}
              {Array.isArray(info.top_features) && (
                <Factors name={name} features={info.top_features} explanation={info.explanation} />
              )}
              <FairnessNote note={info.fairness_note} />
              {canExplain && !info.error && (
                <div>
                  <Button icon="file" onClick={() => onNarrative(name)}
                    loading={narrative?.type === name && narrative.loading} loadingText="Writing the explanation">
                    Explain this score in plain words
                  </Button>
                </div>
              )}
              {/* FR-3.3.2: a pending follow-up for this target only; the API keeps the role rules */}
              {canSuggest && !info.error && patient.patient_id && isLiveTarget(name) && (
                <SuggestFollowUp patientId={patient.patient_id} target={name} />
              )}
              {/* FR-3.4.3 and FR-3.4.2: only for a role with override_predictions; the API enforces the same */}
              {canReview && !info.error && Number.isFinite(Number(info.probability)) && (patient.patient_id)
                && isLiveTarget(name) && (
                <Grid min="md" gap={6}>
                  {/* the target in each title, for screen readers only, so the cards' names are not all the same */}
                  <Card title={<>Rate this score<span className="sr-only">: {targetLabel(name)}</span></>} titleAs="h3">
                    <RatePrediction patientId={patient.patient_id} target={name} />
                  </Card>
                  <Card title={<>Override this score<span className="sr-only">: {targetLabel(name)}</span></>} titleAs="h3"
                    description="Your estimate and reason are kept with the record. The model score is not changed.">
                    <OverridePrediction patientId={patient.patient_id} target={name} probability={Number(info.probability)} />
                  </Card>
                </Grid>
              )}
            </Stack>
          </Card>
        ))}
      </Grid>

      <NextConditions data={patient.next_conditions} />

      {narrative && (
        <Card title={`Explanation: ${targetLabel(narrative.type)}`}>
          {narrative.loading ? <Skeleton label="Writing the explanation" lines={3} height={18} /> : narrative.error ? (
            <Alert tone="danger" title="The explanation could not be written."
              action={<Button icon="refresh" onClick={() => onNarrative(narrative.type)}>Try again</Button>}>
              The scores above are unaffected.
            </Alert>
          ) : (
            <>
              <p className="cl-prose">{narrative.narrative}</p>
              <p className="cl-source">
                Written from the factors above{narrative.narrative_source ? ` (source: ${pretty(narrative.narrative_source)})` : ''}.
                Check it against the record before acting on it.
              </p>
            </>
          )}
        </Card>
      )}
    </Stack>
  );
}

// ---- Adherence ----

export function AdherenceSection({ patient }: { patient: any }) {
  const summary = patient.adherence_summary || [];
  const recent = patient.recent_adherence || [];

  // daily share of doses taken, from the recent dose events
  const dailyMap: Record<string, { total: number; taken: number }> = {};
  recent.forEach((e: any) => {
    if (!dailyMap[e.event_date]) dailyMap[e.event_date] = { total: 0, taken: 0 };
    dailyMap[e.event_date].total++;
    if (e.taken) dailyMap[e.event_date].taken++;
  });
  const chartData = Object.entries(dailyMap)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, v]) => ({ date: formatDate(date).replace(/, \d{4}$/, ''), rate: Math.round(v.taken / v.total * 100) }));
  const dates = Object.keys(dailyMap).sort();
  const simulatedDoses = recent.filter(isSimulated).length;

  return (
    <Stack gap={6}>
      <Card title="Doses taken per day, last 30 days"
        description={dates.length ? `${formatDate(dates[0])} to ${formatDate(dates[dates.length - 1])}` : undefined}>
        {simulatedDoses > 0 && (
          <p data-testid="simulated-doses"><SimulatedBadge /> {num(simulatedDoses)} of {num(recent.length)} dose
            reports in this window are simulated.</p>
        )}
        {chartData.length === 0 ? (
          <EmptyState title="No dose events in the last 30 days for this patient." />
        ) : (
          <TrendChart data={chartData} x="date" y="rate" name="Doses taken" unit="%" max={100}
            label={`Share of doses taken per day, ${chartData.length} days, from ${formatDate(dates[0])} to ${formatDate(dates[dates.length - 1])}`} />
        )}
      </Card>

      {'claim_reliability' in patient && <ClaimCheck check={patient.claim_reliability} />}

      <DataTable caption="Adherence by medication" rows={summary} rowKey={(a: any) => a.medication_name} maxHeight={null}
        emptyTitle="No adherence records for this patient yet." columns={[
          { key: 'medication_name', header: 'Medication', rowHeader: true, render: (a: any) => sentence(a.medication_name) },
          { key: 'adherence_pct', header: 'Doses taken', numeric: true, render: (a: any) => (a.adherence_pct == null ? '-' : `${num(a.adherence_pct, 1)}%`) },
          { key: 'taken', header: 'Taken of scheduled', numeric: true, render: (a: any) => `${num(a.taken_count)} of ${num(a.total_events)}` },
          { key: 'avg_latency_min', header: 'Average time to respond', numeric: true, render: (a: any) => withUnit(a.avg_latency_min, 'min') },
          { key: 'period', header: 'Period', minWidth: 240, render: (a: any) => `${formatDate(a.first_event)} to ${formatDate(a.last_event)}` },
        ]} />
    </Stack>
  );
}

// How far the patient's own dose answers hold up against refills and ER visits (physician and nurse only; the
// field is absent for every other role, so the card is too). Words, icon and colour for each label.
const CLAIM_LABEL: Record<string, { text: string; tone: Tone; icon: IconName }> = {
  consistent: { text: 'Consistent', tone: 'success', icon: 'check-circle' },
  mixed: { text: 'Mixed', tone: 'warning', icon: 'alert-triangle' },
  inconsistent: { text: 'Not consistent', tone: 'danger', icon: 'alert-octagon' },
  not_enough_data: { text: 'Not enough data', tone: 'neutral', icon: 'help-circle' },
};

function pct(v: number | null | undefined): string {
  return v == null ? 'Not available' : `${num(v, 1)}%`;
}

export function ClaimCheck({ check }: { check: any }) {
  if (!check) {
    return (
      <Card title="Dose answers checked against refills">
        <EmptyState title="No dose answers or refills to check yet." />
      </Card>
    );
  }
  if (check.error) {
    return (
      <Alert tone="danger" title="The check of dose answers could not be loaded.">
        Reload the page to try again. The adherence table below is not affected.
      </Alert>
    );
  }
  const label = CLAIM_LABEL[check.label] || CLAIM_LABEL.not_enough_data;
  const [lo, hi] = check.interval || [];
  return (
    <Card title="Dose answers checked against refills" data-testid="claim-check"
      description="Effective adherence blends what the patient reports with refill records, weighted by how well past answers held up.">
      <Stack gap={4}>
        <StatGroup>
          <Stat label="Effective adherence" value={pct(check.effective_adherence_pct)}
            detail={check.claimed_adherence_pct != null && check.refill_adherence_pct == null ? 'No refills to check against yet' : undefined} />
          <Stat label="Reported by the patient" value={pct(check.claimed_adherence_pct)} />
          <Stat label="From pharmacy refills" value={pct(check.refill_adherence_pct)} />
        </StatGroup>
        <p>
          <span className="sr-only">Reliability of dose answers: </span>
          <Badge tone={label.tone} icon={label.icon} data-claim={check.label}>{label.text}</Badge>{' '}
          <span className="ui-tabular">
            {`${num(Math.round(check.reliability * 100))}% of checks confirmed, likely between ${num(Math.round(lo * 100))}% and ${num(Math.round(hi * 100))}%`}
            {` (${num(check.checks)} ${check.checks === 1 ? 'check' : 'checks'}: ${num(check.checks_confirmed)} confirmed, ${num(check.checks_contradicted)} contradicted)`}
          </span>
        </p>
        {check.er_reason && <p data-testid="claim-er-reason"><strong>Lowered by:</strong> {check.er_reason}</p>}
        {check.missing?.length > 0 && (
          <ul className="ui-list" aria-label="What is missing">
            {check.missing.map((m: string) => <li key={m}>{m}</li>)}
          </ul>
        )}
      </Stack>
    </Card>
  );
}

// ---- Medication reminders ----

export function RemindersSection({ lazy, onRetry }: { lazy: Lazy; onRetry: () => void }) {
  return (
    <LazyState lazy={lazy} what="medication reminders" onRetry={onRetry}>
      {data => {
        // the same Simulated label as the Adherence tab: these counts and dates come from the same dose reports
        const reports = (data.medications || []).flatMap((m: any) => m.recent_adherence || []);
        const simulatedDoses = reports.filter(isSimulated).length;
        return (
          <Stack gap={4}>
            {simulatedDoses > 0 && (
              <p data-testid="simulated-reminder-doses"><SimulatedBadge /> {num(simulatedDoses)} of {num(reports.length)} dose
                reports in the last 7 days are simulated.</p>
            )}
            <DataTable caption="Reminder schedule and doses taken in the last 7 days"
              rows={data.medications || []} rowKey={(m: any) => m.medication_id} maxHeight={null}
              emptyTitle="No active medications with reminders for this patient." columns={[
                { key: 'medication_name', header: 'Medication', rowHeader: true, render: (m: any) => sentence(m.medication_name) },
                { key: 'dose', header: 'Dose', render: (m: any) => [m.dosage, pretty(m.frequency)].filter(Boolean).join(', ') || '-' },
                { key: 'due', header: 'Dose due', numeric: true, render: (m: any) => m.reminder_timeline?.due_time || '-' },
                { key: 'warnings', header: 'Reminders sent at', numeric: true,
                  render: (m: any) => (m.reminder_timeline
                    ? `${m.reminder_timeline.warning_15min}, ${m.reminder_timeline.warning_5min}` : '-') },
                { key: 'recent_rate', header: 'Taken, last 7 days', numeric: true, render: (m: any) => {
                  const events = m.recent_adherence || [];
                  const taken = events.filter((e: any) => e.taken).length;
                  if (!events.length) return 'No doses recorded';
                  return <>{`${num(m.recent_rate)}% (${taken} of ${events.length})`}{events.some(isSimulated) && <> <SimulatedBadge /></>}</>;
                } },
                { key: 'missed', header: 'Missed on', render: (m: any) => {
                  const missed = (m.recent_adherence || []).filter((e: any) => !e.taken);
                  if (!missed.length) return 'None';
                  return missed.map((e: any, i: number) => (
                    <span key={`${e.event_date}-${i}`}>{i > 0 && ', '}{formatDate(e.event_date).replace(/, \d{4}$/, '')}
                      {isSimulated(e) && <> <SimulatedBadge /></>}</span>
                  ));
                } },
              ]} />
          </Stack>
        );
      }}
    </LazyState>
  );
}

// ---- Trust scores and adherence patterns (FR-3.2.3, FR-3.2.5) ----

const ARCHETYPE_TONE: Record<string, 'success' | 'info' | 'warning' | 'danger'> = {
  consistent_adherer: 'success', occasional_skipper: 'info', chronic_non_adherer: 'danger', unreliable_reporter: 'warning',
};

// One row per medication: the trust score and, next to it, the adherence pattern the server named from that score
// and its components (backend/app/services/trust_score.py adherence_archetype). The pattern informs; it decides nothing.
export function TrustSection({ lazy, onRetry }: { lazy: Lazy; onRetry: () => void }) {
  return (
    <LazyState lazy={lazy} what="trust scores" onRetry={onRetry}>
      {data => (
        <Stack gap={4}>
          <p className="ui-text-secondary">
            Trust in the patient&apos;s own dose reports, per medication. 0.85 and above is a Consistent Adherer, 0.6 up to
            0.85 an Occasional Skipper, below 0.6 a Chronic Non-Adherer. An Unreliable Reporter answers with very even
            response times, or reports most doses taken while refills come 25% or more late.
          </p>
          <DataTable caption="Trust score and adherence pattern per medication"
            rows={data.trust_scores || []} rowKey={(t: any) => t.medication_name} maxHeight={null}
            emptyTitle="No medications with doses in the last 90 days."
            emptyDescription="Trust scores look at the last 90 days before today, so a record whose doses all lie further back shows none." columns={[
              { key: 'medication_name', header: 'Medication', rowHeader: true, render: (t: any) => sentence(t.medication_name) },
              { key: 'score', header: 'Trust score', numeric: true,
                render: (t: any) => (typeof t.score === 'number' ? t.score.toFixed(2) : '-') },
              { key: 'archetype', header: 'Adherence pattern', minWidth: 170, render: (t: any) => (t.archetype
                ? <Badge tone={ARCHETYPE_TONE[t.archetype.key] || 'neutral'}>{t.archetype.label}</Badge> : '-') },
              { key: 'why', header: 'Why', minWidth: 220, render: (t: any) => t.archetype?.rule || '-' },
              { key: 'next', header: 'Suggested next step', minWidth: 200, render: (t: any) => t.archetype?.action || '-' },
            ]} />
        </Stack>
      )}
    </LazyState>
  );
}

// ---- 5-year analysis ----

export function LongitudinalSection({ lazy, onRetry }: { lazy: Lazy; onRetry: () => void }) {
  return (
    <LazyState lazy={lazy} what="5-year analysis" onRetry={onRetry}>
      {data => {
        const adh = data.trend_data?.adherence_quarterly || [];
        const vit = data.trend_data?.vital_trends || [];
        const enc = data.trend_data?.encounter_yearly || [];
        const quarters = Array.from(new Set([...adh.map((q: any) => q.quarter), ...vit.map((q: any) => q.quarter)])).sort() as string[];
        const rows = quarters.map(q => ({ quarter: q, ...vit.find((v: any) => v.quarter === q), ...adh.find((a: any) => a.quarter === q) }));
        if (!rows.length && !enc.length && !data.narrative) {
          return <EmptyState title="Not enough history for a 5-year analysis of this patient." />;
        }
        return (
          <Stack gap={6}>
            {data.narrative && (
              <Card title="Summary of the last 5 years">
                <p className="cl-prose">{data.narrative}</p>
                <p className="cl-source">
                  Written from the figures below{data.narrative_source ? ` (source: ${pretty(data.narrative_source)})` : ''}.
                  Check it against the record before acting on it.
                </p>
              </Card>
            )}
            {adh.length > 0 && (
              <Card title="Doses taken per quarter">
                <TrendChart data={adh} x="quarter" y="rate" name="Doses taken" unit="%" max={100}
                  label={`Share of doses taken per quarter, ${adh.length} quarters from ${adh[0].quarter} to ${adh[adh.length - 1].quarter}`} />
              </Card>
            )}
            {rows.length > 0 && (
              <DataTable caption="Quarterly averages" rows={rows} rowKey={(r: any) => r.quarter} emptyTitle="" columns={[
                { key: 'quarter', header: 'Quarter starting', rowHeader: true },
                { key: 'rate', header: 'Doses taken', numeric: true, render: (r: any) => (r.rate == null ? '-' : `${num(r.rate, 1)}%`) },
                { key: 'avg_latency', header: 'Time to respond', numeric: true, render: (r: any) => withUnit(r.avg_latency, 'min', 1) },
                { key: 'avg_sbp', header: 'Systolic BP', numeric: true, render: (r: any) => withUnit(r.avg_sbp, 'mmHg', 1) },
                { key: 'avg_dbp', header: 'Diastolic BP', numeric: true, render: (r: any) => withUnit(r.avg_dbp, 'mmHg', 1) },
                { key: 'avg_hr', header: 'Heart rate', numeric: true, render: (r: any) => withUnit(r.avg_hr, 'bpm', 1) },
              ]} />
            )}
            {enc.length > 0 && (
              <DataTable caption="Encounters per year" rows={enc} rowKey={(e: any) => `${e.year}-${e.encounter_type}`}
                maxHeight={null} emptyTitle="" columns={[
                  { key: 'year', header: 'Year', rowHeader: true },
                  { key: 'encounter_type', header: 'Type', render: (e: any) => sentence(e.encounter_type) },
                  { key: 'count', header: 'Encounters', numeric: true, render: (e: any) => num(e.count) },
                ]} />
            )}
          </Stack>
        );
      }}
    </LazyState>
  );
}

// ---- Similar patients ----

export function SimilarSection({ lazy, onRetry }: { lazy: Lazy; onRetry: () => void }) {
  return (
    <LazyState lazy={lazy} what="similar patients" onRetry={onRetry}>
      {data => {
        const prediction = data.predicted_behavior || {};
        const rows = (data.similar_patients || []).map((s: any, i: number) => ({ ...s, rank: i + 1 }));
        return (
          <Stack gap={6}>
            {prediction.predicted_adherence_rate != null && (
              <Card title="Expected behaviour, from similar patients">
                <StatGroup label="Expected behaviour">
                  <Stat label="Expected share of doses taken" value={`${num(prediction.predicted_adherence_rate, 1)}%`} />
                  <Stat label="Likely adherence group" value={sentence(prediction.likely_archetype) || '-'} />
                  <Stat label="Confidence" value={sentence(prediction.confidence) || '-'} />
                </StatGroup>
              </Card>
            )}
            <DataTable caption={`Most similar patients (${rows.length}). Names are not shown: most are outside your care team.`}
              rows={rows} rowKey={(s: any) => String(s.rank)} maxHeight={null}
              emptyTitle="No similar patients were found for this patient." columns={[
                { key: 'rank', header: 'Match', rowHeader: true, render: (s: any) => `Match ${s.rank}` },
                { key: 'age', header: 'Age', numeric: true, render: (s: any) => withUnit(s.age, 'years') },
                { key: 'gender', header: 'Sex', render: (s: any) => sexLabel(s.gender) },
                { key: 'adherence_archetype', header: 'Adherence group', render: (s: any) => sentence(s.adherence_archetype) || '-' },
                { key: 'avg_adherence_pct', header: 'Doses taken', numeric: true,
                  render: (s: any) => (s.avg_adherence_pct == null ? '-' : `${num(s.avg_adherence_pct, 1)}%`) },
                { key: 'similarity_score', header: 'Similarity', numeric: true,
                  render: (s: any) => (s.similarity_score == null ? '-' : `${num(s.similarity_score, 1)}%`) },
              ]} />
          </Stack>
        );
      }}
    </LazyState>
  );
}

// ---- Labs and vitals ----

function labRange(l: any): string {
  const lo = l.reference_low, hi = l.reference_high;
  if (lo == null && hi == null) return 'Not supplied';
  const unit = l.unit ? ` ${l.unit}` : '';
  if (lo != null && hi != null) return `${num(lo, 1)} to ${num(hi, 1)}${unit}`;
  return lo != null ? `${num(lo, 1)} or more${unit}` : `${num(hi, 1)} or less${unit}`;
}

// Where the value sits against its stored reference range, in words and an icon (never colour alone). No status
// when the row has no range: the range column says "Not supplied" instead.
const RANGE_STATUS = {
  low: { text: 'Low', tone: 'warning', icon: 'alert-triangle' },
  normal: { text: 'Normal', tone: 'success', icon: 'check-circle' },
  high: { text: 'High', tone: 'warning', icon: 'alert-triangle' },
} as const;

export function labRangeStatus(l: any): keyof typeof RANGE_STATUS | null {
  const lo = l.reference_low, hi = l.reference_high, v = l.value;
  if (v == null || (lo == null && hi == null)) return null;
  if (lo != null && v < lo) return 'low';
  if (hi != null && v > hi) return 'high';
  return 'normal';
}

function LabValue({ lab }: { lab: any }) {
  const status = labRangeStatus(lab);
  const s = status ? RANGE_STATUS[status] : null;
  return (
    <span className="cl-lab-value">
      <span className="ui-tabular">{`${num(lab.value, 1)}${lab.unit ? ` ${lab.unit}` : ''}`}</span>
      {s && <Badge tone={s.tone} icon={s.icon} data-range={status!}>{s.text}</Badge>}
    </span>
  );
}

function LabFlag({ flag }: { flag: string | null | undefined }) {
  const f = (flag || '').toLowerCase();
  // no flag on the row is not a finding: say so instead of implying the lab marked it normal
  if (!f) return <>Not flagged</>;
  if (f === 'normal') return <>Normal</>;
  if (f.includes('critical') || f.includes('panic')) return <Badge tone="danger">{sentence(flag)}</Badge>;
  return <Badge tone="warning">{sentence(flag)}</Badge>;
}

export function LabsSection({ patient }: { patient: any }) {
  const labs = [...(patient.labs || [])].sort((a: any, b: any) => String(b.lab_date).localeCompare(String(a.lab_date)));
  const vitals = [...(patient.vitals || [])].slice(-12).reverse();

  // one trend chart per test (up to four), oldest to newest
  const byTest: Record<string, any[]> = {};
  [...labs].reverse().forEach((l: any) => {
    (byTest[l.test_name] ||= []).push({ date: formatDate(l.lab_date), value: l.value, unit: l.unit });
  });
  const charted = Object.entries(byTest).filter(([, d]) => d.length > 1).slice(0, 4);

  return (
    <Stack gap={6}>
      {'labs' in patient && (
        <DataTable caption="Lab results, newest first" rows={labs} rowKey={(l: any) => l.lab_id}
          emptyTitle="No lab results on file for this patient." columns={[
            { key: 'test_name', header: 'Test', rowHeader: true, render: (l: any) => sentence(l.test_name) },
            { key: 'value', header: 'Result', numeric: true, minWidth: 160, render: (l: any) => <LabValue lab={l} /> },
            { key: 'range', header: 'Reference range', render: labRange },
            { key: 'flag', header: 'Flag', render: (l: any) => <LabFlag flag={l.flag} /> },
            { key: 'lab_date', header: 'Collected', minWidth: 128, render: (l: any) => formatDate(l.lab_date) },
          ]} />
      )}
      {charted.length > 0 && (
        <Grid min="lg" gap={6}>
          {charted.map(([test, data]) => {
            const unit = data[0].unit || '';
            return (
              <Card key={test} title={`${sentence(test)}${unit ? ` (${unit})` : ''}`} titleAs="h2">
                <TrendChart data={data} x="date" y="value" name={sentence(test)} unit={unit}
                  label={`${sentence(test)} in ${unit || 'units as recorded'}, ${data.length} results from ${data[0].date} to ${data[data.length - 1].date}`} />
              </Card>
            );
          })}
        </Grid>
      )}
      {'vitals' in patient && (
        <DataTable caption="Recent vitals (latest 12), newest first" rows={vitals} rowKey={(v: any) => v.vital_id}
          emptyTitle="No vitals on file for this patient." columns={[
            { key: 'vital_date', header: 'Date', rowHeader: true, minWidth: 128, render: (v: any) => (
              <>{formatDate(v.vital_date)}{isSimulated(v) && <> <SimulatedBadge /></>}</>
            ) },
            { key: 'systolic_bp', header: 'Systolic BP', numeric: true, render: (v: any) => (
              <>{withUnit(v.systolic_bp, 'mmHg')}{v.systolic_bp > 140 && <> <Badge tone="warning">Above 140</Badge></>}</>
            ) },
            { key: 'diastolic_bp', header: 'Diastolic BP', numeric: true, render: (v: any) => withUnit(v.diastolic_bp, 'mmHg') },
            { key: 'heart_rate', header: 'Heart rate', numeric: true, render: (v: any) => withUnit(v.heart_rate, 'bpm') },
            { key: 'temperature', header: 'Temperature', numeric: true, render: (v: any) => withUnit(v.temperature, '°F', 1) },
            { key: 'spo2', header: 'SpO2', numeric: true, render: (v: any) => (
              <>{v.spo2 == null ? '-' : `${num(v.spo2)}%`}{v.spo2 != null && v.spo2 < 94 && <> <Badge tone="warning">Below 94</Badge></>}</>
            ) },
            { key: 'weight_lbs', header: 'Weight', numeric: true, render: (v: any) => withUnit(v.weight_lbs, 'lb', 1) },
          ]} />
      )}
    </Stack>
  );
}
