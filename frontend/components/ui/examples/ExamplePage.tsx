'use client';
import { useEffect, useState, type ReactNode } from 'react';
import Nav from '../../Nav';
import {
  Alert, Button, ButtonLink, Card, Checkbox, ConfirmDialog, DataTable, Field, FilterBar, PageContainer, PageHeader,
  RiskBadge, Select, Skeleton, Stack, Stat, StatGroup, Badge, useNewKeys, useToast, type Column,
} from '..';

// The reference layout for a redone page. It is not a route: copy its structure into the real page and keep that
// page's own data calls, state and behaviour. In a real page `load` and `remove` are api(...) calls from
// lib/api.ts. Every state a page can be in is here: loading (skeleton shaped like the content), failed (Alert),
// empty (DataTable's empty state), loaded, a filtered list, and a destructive action behind ConfirmDialog with a
// toast once it is done.

export type ExampleItem = {
  id: string;
  patient: string;
  medication: string;
  adherence: number | null;
  risk: string | null;
  paused: boolean;
};

const RISKS = [
  { value: '', label: 'All' },
  { value: 'high', label: 'High' },
  { value: 'moderate', label: 'Moderate' },
  { value: 'low', label: 'Low' },
];

export default function ExamplePage({ load, remove }:
  { load: () => Promise<ExampleItem[]>; remove: (id: string) => Promise<void> }) {
  const toast = useToast();
  const [items, setItems] = useState<ExampleItem[] | null>(null);
  const [error, setError] = useState('');
  const [risk, setRisk] = useState('');
  const [pausedOnly, setPausedOnly] = useState(false);
  const [removing, setRemoving] = useState<ExampleItem | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    load().then(setItems).catch(() => setError('The medication list is not available right now. Try again later.'));
  }, []);

  const shown = (items ?? []).filter(i => (!risk || i.risk === risk) && (!pausedOnly || i.paused));
  // rows that arrive later (a poll, a save) fade in once; null while loading, and a new filter is a fresh load
  const fresh = useNewKeys(items ? shown.map(i => i.id) : null, `${risk}|${pausedOnly}`);

  async function confirmRemove() {
    if (!removing) return;
    setBusy(true);
    try {
      await remove(removing.id);
      setItems(list => (list ?? []).filter(i => i.id !== removing.id));
      toast.show({ tone: 'success', title: 'Medication removed', description: `${removing.medication} for ${removing.patient}` });
      setRemoving(null);
    } catch {
      toast.show({ tone: 'danger', title: 'Could not remove the medication', description: 'Nothing was changed. Try again.' });
    } finally {
      setBusy(false);
    }
  }

  const columns: Column<ExampleItem>[] = [
    { key: 'patient', header: 'Patient', minWidth: 160 },
    { key: 'medication', header: 'Medication', minWidth: 140 },
    { key: 'adherence', header: 'Adherence', numeric: true,
      render: r => (r.adherence == null ? 'No data' : `${r.adherence}%`) },
    { key: 'risk', header: 'Risk', render: r => <RiskBadge level={r.risk} /> },
    { key: 'status', header: 'Status',
      render: r => (r.paused ? <Badge tone="warning">Paused</Badge> : <Badge tone="success">Active</Badge>) },
    { key: 'actions', header: <span className="sr-only">Actions</span>,
      render: r => (
        <Button variant="ghost" icon="trash" onClick={() => setRemoving(r)}
          aria-label={`Remove ${r.medication} for ${r.patient}`}>Remove</Button>
      ) },
  ];

  let body: ReactNode;
  if (error) {
    body = <Alert tone="danger" title="Could not load the list">{error}</Alert>;
  } else if (!items) {
    body = (
      <Stack gap={6}>
        <Skeleton label="Loading medications..." height={96} />
        <Skeleton lines={5} height={44} />
      </Stack>
    );
  } else {
    const high = items.filter(i => i.risk === 'high').length;
    const known = items.filter(i => i.adherence != null);
    const avg = known.length ? Math.round(known.reduce((s, i) => s + i.adherence!, 0) / known.length) : null;
    body = (
      <Stack gap={6}>
        <StatGroup label="Summary">
          <Stat label="Patients" value={new Set(items.map(i => i.patient)).size} />
          <Stat label="Average adherence" value={avg == null ? 'No data' : `${avg}%`} detail="Last 30 days" />
          <Stat label="High risk" value={high} status={high > 0 ? <RiskBadge level="high" /> : undefined} />
        </StatGroup>
        <Card title="Medications" description="One row per active prescription.">
          <FilterBar label="Filter medications">
            <Field label="Risk">
              <Select value={risk} onChange={e => setRisk(e.target.value)}>
                {RISKS.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
              </Select>
            </Field>
            <Checkbox label="Paused only" checked={pausedOnly} onChange={e => setPausedOnly(e.target.checked)} />
          </FilterBar>
          <DataTable caption="Medications by patient" captionHidden columns={columns} rows={shown} rowKey={r => r.id}
            isNew={r => fresh.has(r.id)}
            emptyTitle="No medications match these filters"
            emptyDescription="Change the filters to see more." />
        </Card>
      </Stack>
    );
  }

  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Medications" description="Prescriptions for patients on your care team."
          actions={<ButtonLink href="/approvals" variant="primary" icon="chevron-right">Open the approval queue</ButtonLink>} />
        {body}
      </PageContainer>
      <ConfirmDialog open={!!removing} title="Remove this medication?"
        message={removing ? `${removing.medication} will no longer show for ${removing.patient}.` : ''}
        confirmLabel="Remove medication" loading={busy} onConfirm={confirmRemove} onCancel={() => setRemoving(null)} />
    </div>
  );
}
