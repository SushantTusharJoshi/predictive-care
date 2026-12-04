'use client';
import { useEffect, useState } from 'react';
import { Alert, Card, DataTable, Skeleton, Stack, type Column } from '../ui';
import { api } from '../../lib/api';

// Research seed (reliance): how clinicians follow the model, from GET /oversight/reliance (admin only, aggregates
// only, backend/app/services/reliance.py). Override rate and median decision time with and without the explanation
// viewed, and the follow rate when the model was right and when it was wrong. Counts under the server's minimum
// show "too few decisions". Study data: nothing here feeds retraining.

type Group = { decisions: number; overrides: number; override_rate: number | null; timed_decisions: number;
  median_seconds: number | null };
type Correct = { decisions: number; followed: number; follow_rate: number | null };
export type Reliance = {
  total_decisions: number; groups: Record<string, Group>; by_model_correctness: Record<string, Correct>;
  outcome_unknown: number; data_latest: string | null; rules: { right: string; min_decisions: number };
};

export const TOO_FEW = 'too few decisions';
const GROUP_LABEL: Record<string, string> = {
  viewed: 'Explanation viewed', not_viewed: 'Explanation not viewed', not_recorded: 'Not recorded (older clients)',
};
const CORRECT_LABEL: Record<string, string> = { model_right: 'Model was right', model_wrong: 'Model was wrong' };
const rate = (r: number | null) => (r == null ? TOO_FEW : `${(r * 100).toFixed(1)}%`);

type GroupRow = Group & { id: string };
type CorrectRow = Correct & { id: string };

const groupColumns: Column<GroupRow>[] = [
  { key: 'group', header: 'Group', rowHeader: true, render: r => GROUP_LABEL[r.id] || r.id },
  { key: 'decisions', header: 'Decisions', numeric: true },
  { key: 'overrides', header: 'Overrides', numeric: true },
  { key: 'override_rate', header: 'Override rate', numeric: true, render: r => rate(r.override_rate) },
  { key: 'median_seconds', header: 'Median seconds to decide', numeric: true,
    render: r => (r.median_seconds == null ? TOO_FEW : `${r.median_seconds} s (${r.timed_decisions} timed)`) },
];

const correctColumns: Column<CorrectRow>[] = [
  { key: 'case', header: 'Case', rowHeader: true, render: r => CORRECT_LABEL[r.id] || r.id },
  { key: 'decisions', header: 'Decisions', numeric: true },
  { key: 'followed', header: 'Followed', numeric: true },
  { key: 'follow_rate', header: 'Follow rate', numeric: true, render: r => rate(r.follow_rate) },
];

export function ReliancePanel() {
  const [data, setData] = useState<Reliance | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api('/oversight/reliance')
      .then((d: Reliance) => (d && d.groups && d.by_model_correctness ? setData(d) : setFailed(true)))
      .catch(() => setFailed(true));
  }, []);

  return (
    <Card title="Reliance on the model (research seed)"
      description="How often caregivers follow the model, with and without opening its explanation first. Study data only; it is never used for training.">
      {failed ? (
        <Alert tone="warning" role={null}>The reliance figures could not be loaded.</Alert>
      ) : !data ? (
        <Skeleton label="Loading reliance figures" height={120} />
      ) : (
        <Stack gap={4}>
          <DataTable caption="Override rate and decision time by explanation viewed"
            columns={groupColumns} rowKey={r => r.id} maxHeight={null}
            rows={Object.entries(data.groups).map(([id, g]) => ({ id, ...g }))} emptyTitle="No decisions yet" />
          <DataTable caption="Follow rate when the model was right and when it was wrong"
            columns={correctColumns} rowKey={r => r.id} maxHeight={null}
            rows={Object.entries(data.by_model_correctness).map(([id, c]) => ({ id, ...c }))}
            emptyTitle="No decisions with a known outcome yet" />
          <p className="ui-text-secondary ui-text-sm">
            {data.total_decisions} decisions in all; {data.outcome_unknown} recommendation decisions without a known
            outcome yet. Right means: {data.rules.right}. Fewer than {data.rules.min_decisions} decisions show
            &quot;{TOO_FEW}&quot;.
          </p>
        </Stack>
      )}
    </Card>
  );
}
