'use client';
import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { Alert, Badge, Button, Card, Cluster, DataTable, Skeleton, Stack, Stat, StatGroup } from '../ui';
import { formatDate, num, withUnit } from './format';
import { isSimulated, SimulatedBadge } from './Simulated';

// NFR-4.2.1: daily steps, resting heart rate and sleep from GET /patients/{id}/wearables (backend/app/routers/
// wearables.py). Every row today comes from the simulated clinic, so the card, each row and the device source say so.
// The server decides who sees what: physicians and nurses get the daily rows, the de-identified admin the summary only.
export const WEARABLE_ROLES = ['physician', 'nurse', 'admin'];
const WINDOWS = [30, 90];
const TITLE = 'Simulated wearable data';

type State = { status: 'loading' | 'error' } | { status: 'ok'; data: any };

export function WearablesSection({ patientId }: { patientId: string }) {
  const [days, setDays] = useState(30);
  const [state, setState] = useState<State>({ status: 'loading' });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    setState({ status: 'loading' });
    api(`/patients/${encodeURIComponent(patientId)}/wearables?days=${days}`)
      .then(data => { if (live) setState({ status: 'ok', data }); })
      .catch(() => { if (live) setState({ status: 'error' }); });
    return () => { live = false; };
  }, [patientId, days, attempt]);

  const picker = (
    <Cluster>
      {WINDOWS.map(d => (
        <Button key={d} variant={d === days ? 'secondary' : 'ghost'} aria-pressed={d === days}
          onClick={() => setDays(d)}>Last {d} days</Button>
      ))}
    </Cluster>
  );

  return (
    <Card title={TITLE} actions={picker} data-simulated="true"
      description="From the simulated clinic for this synthetic patient. Not a measurement, and not used by the risk models.">
      {state.status === 'error' && (
        <Alert tone="danger" title="The wearable data could not be loaded."
          action={<Button icon="refresh" onClick={() => setAttempt(a => a + 1)}>Try again</Button>}>
          Check your connection, then try again.
        </Alert>
      )}
      {state.status === 'loading' && <Skeleton label="Loading the wearable data" lines={4} height={24} />}
      {state.status === 'ok' && <WearableBody data={state.data} />}
    </Card>
  );
}

function WearableBody({ data }: { data: any }) {
  const s = data.summary || {};
  const readings = [...(data.readings || [])].reverse();   // newest first
  return (
    <Stack gap={4}>
      <p>
        <Badge tone="neutral" icon={false}>Simulated</Badge>{' '}
        Device source: {(data.sources || []).map((x: any) => x.device).join(', ') || '-'}
      </p>
      <StatGroup label={`Wearable summary, last ${data.days} days`}>
        <Stat label="Days with data" value={num(s.days_with_data)} detail={`of the last ${data.days}`} />
        <Stat label="Average steps" value={num(s.mean_steps)} />
        <Stat label="Average resting heart rate" value={withUnit(s.mean_resting_hr, 'bpm', 1)} />
        <Stat label="Average sleep" value={withUnit(s.mean_sleep_hours, 'h', 1)} />
      </StatGroup>
      {'readings' in data ? (
        <DataTable caption={`Simulated daily readings, last ${data.days} days, newest first`} rows={readings}
          rowKey={(r: any) => r.day} maxHeight="min(60vh, 480px)"
          emptyTitle="No wearable data for this patient in this window."
          emptyDescription="Only some simulated patients have a wearable." columns={[
            { key: 'day', header: 'Day', rowHeader: true, minWidth: 128, render: (r: any) => (
              <>{formatDate(r.day)}{isSimulated(r) && <> <SimulatedBadge /></>}</>
            ) },
            { key: 'steps', header: 'Steps', numeric: true, render: (r: any) => num(r.steps) },
            { key: 'resting_hr', header: 'Resting heart rate', numeric: true, render: (r: any) => withUnit(r.resting_hr, 'bpm') },
            { key: 'sleep_hours', header: 'Sleep', numeric: true, render: (r: any) => withUnit(r.sleep_hours, 'h', 1) },
          ]} />
      ) : (
        <p className="ui-text-secondary">Daily readings and dates are not shown in the de-identified view.</p>
      )}
    </Stack>
  );
}
