import { describe, expect, it } from 'vitest';
import { axe } from 'jest-axe';
import { act, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import {
  Alert, Badge, Button, Card, ConfirmDialog, DataTable, Dialog, EmptyState, Field, Icon, ICON_NAMES, Input,
  PageContainer, PageHeader, RiskBadge, Select, Skeleton, Tabs, ThemeToggle, ToastProvider, useToast,
} from '../../components/ui';
import { expectNoAxeViolations } from '../helpers/axe';

// Every shared component renders with no axe violations at any impact, in its main variants.

type Row = { id: string; name: string; score: number };
const ROWS: Row[] = [{ id: 'a', name: 'Metformin', score: 82.5 }, { id: 'b', name: 'Lisinopril', score: 64 }];

describe('axe: no violations', () => {
  it('negative control: the scan does catch an unnamed icon button', async () => {
    const { container } = render(<button type="button"><Icon name="x" /></button>);
    const results = await axe(container);
    expect(results.violations.map(v => v.id)).toContain('button-name');
  });

  it('PageContainer, PageHeader and Card', async () => {
    const { container } = render(
      <PageContainer>
        <PageHeader title="My health" description="Your doses and visits" actions={<Button>Export</Button>} />
        <Card title="My details" description="From your sign-up" actions={<Button variant="ghost">Edit</Button>}>
          <p>Body</p>
        </Card>
        <Card title="Sub" titleAs="h3" as="article">Nested</Card>
        <Card>Plain box</Card>
      </PageContainer>,
    );
    await expectNoAxeViolations(container);
  });

  it('Button in every variant, with an icon and loading', async () => {
    const { container } = render(
      <div>
        <Button variant="primary">Save</Button>
        <Button variant="secondary" icon="plus">Add</Button>
        <Button variant="danger">Delete</Button>
        <Button variant="ghost">Cancel</Button>
        <Button variant="primary" loading loadingText="Saving...">Save</Button>
      </div>,
    );
    await expectNoAxeViolations(container);
  });

  it('Badge in every tone and RiskBadge at every level', async () => {
    const { container } = render(
      <div>
        {(['neutral', 'info', 'success', 'warning', 'danger'] as const).map(t => <Badge key={t} tone={t}>{t}</Badge>)}
        {['high', 'moderate', 'low', null, undefined, 'unknown'].map((l, i) => <RiskBadge key={i} level={l} value="12%" />)}
      </div>,
    );
    await expectNoAxeViolations(container);
  });

  it('Alert in every tone, with title and action', async () => {
    const { container } = render(
      <div>
        <Alert tone="info" title="Heads up">Info text</Alert>
        <Alert tone="success">Saved</Alert>
        <Alert tone="warning" action={<Button>Retry</Button>}>Slow</Alert>
        <Alert tone="danger" title="Could not save">Try again</Alert>
        <Alert tone="info" role={null}>Static note</Alert>
      </div>,
    );
    await expectNoAxeViolations(container);
  });

  it('Field with Input and Select: hint, error and optional', async () => {
    const { container } = render(
      <form aria-label="Example">
        <Field label="Email" hint="We send reminders here"><Input type="email" /></Field>
        <Field label="Phone" optional><Input type="tel" /></Field>
        <Field label="Password" error="Use at least 12 characters"><Input type="password" /></Field>
        <Field label="Role" hint="Pick one">
          <Select defaultValue="nurse"><option value="nurse">Nurse</option><option value="physician">Physician</option></Select>
        </Field>
      </form>,
    );
    await expectNoAxeViolations(container);
  });

  it('DataTable with rows, and its empty state', async () => {
    const columns = [
      { key: 'name', header: 'Medication' },
      { key: 'score', header: 'Doses taken (%)', numeric: true },
    ];
    const { container } = render(
      <div>
        <DataTable caption="Adherence" columns={columns} rows={ROWS} rowKey={r => r.id} emptyTitle="None" isNew={r => r.id === 'b'} />
        <DataTable caption="Visits" columns={columns} rows={[] as Row[]} rowKey={r => r.id} emptyTitle="No visits scheduled." />
      </div>,
    );
    await expectNoAxeViolations(container);
  });

  it('Tabs', async () => {
    const { container } = render(
      <Tabs label="Patient sections" items={[
        { id: 'overview', label: 'Overview', content: <p>Overview body</p> },
        { id: 'meds', label: 'Medications', content: <p>Meds body</p> },
      ]} />,
    );
    await expectNoAxeViolations(container);
  });

  it('Dialog and ConfirmDialog, open', async () => {
    render(
      <div>
        <Dialog open onClose={() => {}} title="Edit visit" description="Change the date" footer={<Button>Save</Button>}>
          <Field label="Date"><Input type="date" /></Field>
        </Dialog>
      </div>,
    );
    await expectNoAxeViolations(document.body);
  });

  it('ConfirmDialog, open', async () => {
    render(<ConfirmDialog open title="Revoke invitation?" message="The link stops working at once."
      confirmLabel="Revoke invitation" onConfirm={() => {}} onCancel={() => {}} />);
    await expectNoAxeViolations(document.body);
  });

  it('Toast in every tone', async () => {
    function Fire() {
      const { show } = useToast();
      useEffect(() => {
        show({ tone: 'success', title: 'Dose recorded', description: 'Metformin, 08:00' });
        show({ tone: 'danger', title: 'Could not save' });
        show({ tone: 'warning', title: 'Slow connection' });
        show({ tone: 'info', title: 'New results' });
      }, []);
      return null;
    }
    const { container } = render(<ToastProvider><Fire /></ToastProvider>);
    await act(async () => {});
    expect(screen.getByText('Dose recorded')).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('Skeleton, EmptyState, ThemeToggle and every icon', async () => {
    const { container } = render(
      <div>
        <Skeleton label="Loading your record..." lines={3} />
        <Skeleton width={120} height={24} />
        <EmptyState title="No medications on file yet." description="Your care team adds them." action={<Button>Refresh</Button>} />
        <ThemeToggle />
        <ThemeToggle compact />
        {ICON_NAMES.map(n => <Icon key={n} name={n} />)}
        <Icon name="info" label="Information" />
      </div>,
    );
    await expectNoAxeViolations(container);
  });
});
