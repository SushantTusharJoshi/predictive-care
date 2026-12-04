'use client';
import { Alert, Badge, DataTable, Stack, type Column } from '../ui';

// Research seed: selection rate (demographic parity) and true positive rate (equal opportunity) per group at the
// target's threshold, from the training run's bias audit (backend/app/ml/train.py parity_gaps). Reporting only.
export type ParityGroup = { group: string; enough_cases: boolean; selection_rate: number | null;
  true_positive_rate: number | null; note?: string };
export type ParityGap = { gap: number; highest: string; lowest: string; flagged: boolean } | null;
export type Parity = { min_positives: number; max_gap: number; groups: ParityGroup[];
  selection_rate_gap: ParityGap; true_positive_rate_gap: ParityGap };

const DIMENSIONS: [string, string][] = [
  ['age_band', 'Age band'], ['gender', 'Gender'], ['race', 'Race'], ['ethnicity', 'Ethnicity'],
  ['insurance_type', 'Insurance type'],
];
const TOO_FEW = 'Too few cases';

const rate = (g: ParityGroup, v: number | null) =>
  (g.enough_cases && v != null ? `${(v * 100).toFixed(1)}%` : <Badge tone="neutral">{TOO_FEW}</Badge>);

function Gap({ gap, maxGap }: { gap: ParityGap; maxGap: number }) {
  if (!gap) return <span className="ui-text-secondary">Fewer than two groups to compare</span>;
  return (
    <>
      {gap.gap.toFixed(3)} ({gap.highest} highest, {gap.lowest} lowest)
      {gap.flagged && <> <Badge tone="warning">Above {maxGap}</Badge></>}
    </>
  );
}

type Row = ParityGroup & { dim: string; label: string };
type DimRow = { dim: string; label: string; parity: Parity };

export function ParityAudit({ target, dimensions }: { target: string; dimensions: Record<string, { by: string; parity?: Parity }> }) {
  const dims: DimRow[] = DIMENSIONS.filter(([d]) => dimensions[d]?.parity)
    .map(([d, label]) => ({ dim: d, label, parity: dimensions[d].parity as Parity }));
  const name = target.replace(/_/g, ' ');
  if (!dims.length) {
    return (
      <p className="ui-text-secondary">
        Selection rate and true positive rate by group: this model was trained before they were reported, so they show
        here after the next training run.
      </p>
    );
  }
  const { min_positives: minPos, max_gap: maxGap } = dims[0].parity;
  const flagged = dims.flatMap(d => ([['selection rate', d.parity.selection_rate_gap], ['true positive rate',
    d.parity.true_positive_rate_gap]] as [string, ParityGap][]).filter(([, g]) => g?.flagged)
    .map(([what, g]) => `${d.label}: ${what} gap ${g!.gap.toFixed(3)} between ${g!.highest} and ${g!.lowest}`));
  const gapColumns: Column<DimRow>[] = [
    { key: 'label', header: 'Dimension', rowHeader: true, minWidth: 120 },
    { key: 'sel', header: 'Largest selection rate gap', minWidth: 220,
      render: d => <Gap gap={d.parity.selection_rate_gap} maxGap={maxGap} /> },
    { key: 'tpr', header: 'Largest true positive rate gap', minWidth: 220,
      render: d => <Gap gap={d.parity.true_positive_rate_gap} maxGap={maxGap} /> },
  ];
  const groupColumns: Column<Row>[] = [
    { key: 'label', header: 'Dimension', minWidth: 120 },
    { key: 'group', header: 'Group', rowHeader: true, minWidth: 140 },
    { key: 'sel', header: 'Selection rate', numeric: true, minWidth: 120, render: g => rate(g, g.selection_rate) },
    { key: 'tpr', header: 'True positive rate', numeric: true, minWidth: 140, render: g => rate(g, g.true_positive_rate) },
  ];
  const rows: Row[] = dims.flatMap(d => d.parity.groups.map(g => ({ ...g, dim: d.dim, label: d.label })));
  return (
    <Stack gap={4}>
      <p className="ui-text-secondary">
        Selection rate is the share of the group flagged at the threshold (demographic parity); true positive rate is
        the share of the group&apos;s actual cases that were flagged (equal opportunity). A gap above {maxGap} is
        flagged. A group needs {minPos} positives to show a rate. Reporting only.
      </p>
      {flagged.length > 0 && (
        <Alert tone="warning" title={`Rate gap above ${maxGap}: ${flagged.length}`}>
          <ul>{flagged.map(f => <li key={f}>{f}</li>)}</ul>
        </Alert>
      )}
      <DataTable caption={`${name}: selection rate and true positive rate gaps`} columns={gapColumns} rows={dims}
        rowKey={d => d.dim} maxHeight={null} emptyTitle="No groups in this run" />
      <DataTable caption={`${name}: selection rate and true positive rate by group`} columns={groupColumns} rows={rows}
        rowKey={g => `${g.dim}-${g.group}`} maxHeight={null} emptyTitle="No groups in this run" />
    </Stack>
  );
}
