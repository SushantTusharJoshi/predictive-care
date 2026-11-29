import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react';
import {
  Badge, ButtonLink, Checkbox, Cluster, Field, Fieldset, FilterBar, Grid, Input, RiskBadge, Select, Stack, Stat,
  StatGroup, Textarea, ToastProvider, useNewKeys,
} from '../../components/ui';
import ExamplePage, { type ExampleItem } from '../../components/ui/examples/ExamplePage';
import { expectNoAxeViolations } from '../helpers/axe';

vi.mock('../../components/Nav', () => ({ default: () => null }));

// The pieces the page redos need beyond the first set: more form controls, layout primitives, key figures, a
// link styled as a button, the arrival hook, and the reference page that puts them together.

describe('form controls', () => {
  it('Textarea inside Field is labelled and described; no axe violations', async () => {
    const { container } = render(
      <form aria-label="Decision">
        <Field label="Reason" hint="Shown to the care team" error="Add a reason"><Textarea /></Field>
        <Field label="Prescription image" optional><Input type="file" accept="image/png" /></Field>
      </form>,
    );
    const box = screen.getByLabelText('Reason');
    expect(box.tagName).toBe('TEXTAREA');
    expect(box.getAttribute('rows')).toBe('3');
    expect(box.getAttribute('aria-invalid')).toBe('true');
    await expectNoAxeViolations(container);
  });

  it('Checkbox: the label toggles it and the hint describes it', async () => {
    const onChange = vi.fn();
    const { container } = render(
      <Fieldset legend="Email me about" hint="You can change this at any time">
        <Checkbox label="Appointments" hint="A day before each visit" onChange={onChange} />
        <Checkbox label="Missed doses" defaultChecked />
      </Fieldset>,
    );
    const box = screen.getByRole('checkbox', { name: /Appointments/ });
    fireEvent.click(screen.getByText('Appointments'));
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(document.getElementById(box.getAttribute('aria-describedby')!)!.textContent).toBe('A day before each visit');
    expect(screen.getByRole('group', { name: 'Email me about' })).toBeTruthy();
    expect((screen.getByRole('checkbox', { name: 'Missed doses' }) as HTMLInputElement).checked).toBe(true);
    await expectNoAxeViolations(container);
  });
});

describe('layout and figures', () => {
  it('Stack, Cluster, Grid and FilterBar render their children with token gaps; no axe violations', async () => {
    const { container } = render(
      <Stack gap={6}>
        <FilterBar label="Filter the queue">
          <Field label="Status"><Select defaultValue="pending"><option value="pending">Pending</option></Select></Field>
          <Checkbox label="Flagged only" />
        </FilterBar>
        <Grid min="sm" as="ul"><li>One</li><li>Two</li></Grid>
        <Cluster justify="between"><Badge>A</Badge><Badge tone="info">B</Badge></Cluster>
      </Stack>,
    );
    expect((container.firstChild as HTMLElement).style.gap).toBe('var(--space-6)');
    expect(screen.getByRole('group', { name: 'Filter the queue' }).className).toBe('ui-filter-bar');
    expect(container.querySelector('ul.ui-grid.ui-grid--sm')).toBeTruthy();
    expect(container.querySelector('.ui-cluster--between')).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('StatGroup is a definition list; a status is words, not colour', async () => {
    const { container } = render(
      <StatGroup label="Summary">
        <Stat label="Patients" value={1204} detail="On your care team" />
        <Stat label="High risk" value={12} status={<RiskBadge level="high" />} />
        <Stat label="Average age" value={null} />
      </StatGroup>,
    );
    const dl = container.querySelector('dl')!;
    expect(dl.getAttribute('aria-label')).toBe('Summary');
    expect(within(dl).getByText('High risk', { selector: 'dt' })).toBeTruthy();
    expect(within(dl).getByText('High risk', { selector: '.ui-badge span' })).toBeTruthy();
    expect(within(dl).getByText('-')).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('ButtonLink is a link with button styling', async () => {
    const { container } = render(<ButtonLink href="/approvals" variant="primary" icon="chevron-right">Open the queue</ButtonLink>);
    const link = screen.getByRole('link', { name: 'Open the queue' });
    expect(link.getAttribute('href')).toBe('/approvals');
    expect(link.className).toContain('ui-button--primary');
    await expectNoAxeViolations(container);
  });
});

describe('useNewKeys', () => {
  it('marks nothing on the first list, then only the keys that arrived', () => {
    const { result, rerender } = renderHook(({ keys, reset }) => useNewKeys(keys, reset),
      { initialProps: { keys: ['a', 'b'], reset: 'all' } });
    expect([...result.current]).toEqual([]);
    rerender({ keys: ['a', 'b', 'c'], reset: 'all' });
    expect([...result.current]).toEqual(['c']);
    rerender({ keys: ['a', 'c'], reset: 'all' });
    expect([...result.current]).toEqual([]);
  });

  it('null while loading: the list that then arrives is a first load', () => {
    const { result, rerender } = renderHook(({ keys }) => useNewKeys(keys),
      { initialProps: { keys: null as string[] | null } });
    rerender({ keys: ['a', 'b'] });
    expect([...result.current]).toEqual([]);
    rerender({ keys: ['a', 'b', 'c'] });
    expect([...result.current]).toEqual(['c']);
  });

  it('treats a new query as a first load, also when its rows come later', () => {
    const { result, rerender } = renderHook(({ keys, reset }) => useNewKeys(keys, reset),
      { initialProps: { keys: ['a', 'b'], reset: 'all' } });
    rerender({ keys: ['a', 'b'], reset: 'high' });
    rerender({ keys: ['x', 'y'], reset: 'high' });
    expect([...result.current]).toEqual([]);
    rerender({ keys: ['x', 'y', 'z'], reset: 'high' });
    expect([...result.current]).toEqual(['z']);
  });
});

const ITEMS: ExampleItem[] = [
  { id: '1', patient: 'Ana Ruiz', medication: 'Metformin', adherence: 92, risk: 'low', paused: false },
  { id: '2', patient: 'Ben Okafor', medication: 'Lisinopril', adherence: 58, risk: 'high', paused: true },
  { id: '3', patient: 'Chen Li', medication: 'Atorvastatin', adherence: null, risk: null, paused: false },
];

function renderExample(load: () => Promise<ExampleItem[]>, remove = vi.fn(async () => {})) {
  const view = render(<ToastProvider><ExamplePage load={load} remove={remove} /></ToastProvider>);
  return { ...view, remove };
}

describe('ExamplePage (the reference layout)', () => {
  it('loading, then loaded with no axe violations', async () => {
    let resolve!: (v: ExampleItem[]) => void;
    const { container } = renderExample(() => new Promise(r => { resolve = r; }));
    expect(screen.getByRole('status').textContent).toContain('Loading medications...');
    await act(async () => resolve(ITEMS));
    expect(screen.getByRole('heading', { level: 1, name: 'Medications' })).toBeTruthy();
    expect(screen.getAllByRole('row')).toHaveLength(4);
    expect(screen.getByText('Not enough data yet')).toBeTruthy();
    expect(container.querySelector('.ui-arrive')).toBeNull();
    await expectNoAxeViolations(container);
  });

  it('filters, and shows the empty state when nothing matches', async () => {
    renderExample(async () => ITEMS);
    await screen.findByRole('table');
    fireEvent.change(screen.getByLabelText('Risk'), { target: { value: 'high' } });
    expect(screen.getAllByRole('row')).toHaveLength(2);
    fireEvent.change(screen.getByLabelText('Risk'), { target: { value: 'low' } });
    fireEvent.click(screen.getByLabelText('Paused only'));
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('No medications match these filters')).toBeTruthy();
  });

  it('removes only after the confirm dialog, then confirms with a toast', async () => {
    const { remove } = renderExample(async () => ITEMS);
    await screen.findByRole('table');
    fireEvent.click(screen.getByRole('button', { name: 'Remove Lisinopril for Ben Okafor' }));
    const dialog = screen.getByRole('alertdialog', { name: 'Remove this medication?' });
    expect(document.activeElement).toBe(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(remove).not.toHaveBeenCalled();
    await act(async () => fireEvent.click(within(dialog).getByRole('button', { name: 'Remove medication' })));
    expect(remove).toHaveBeenCalledWith('2');
    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(screen.getByText('Medication removed')).toBeTruthy();
    expect(screen.queryByText('Ben Okafor')).toBeNull();
  });

  it('a failed load shows an alert', async () => {
    renderExample(async () => { throw new Error('down'); });
    expect((await screen.findByRole('alert')).textContent).toContain('Could not load the list');
  });
});
