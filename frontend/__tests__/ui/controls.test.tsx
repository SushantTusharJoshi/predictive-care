import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import { Button, DataTable, Field, Input, Select, Tabs, ToastProvider, useToast } from '../../components/ui';

describe('Button', () => {
  it('defaults to type="button" and the secondary variant', () => {
    render(<Button>Go</Button>);
    const b = screen.getByRole('button', { name: 'Go' });
    expect(b.getAttribute('type')).toBe('button');
    expect(b.className).toContain('ui-button--secondary');
  });

  it('while loading: disabled, aria-busy, shows the loading text and ignores clicks', () => {
    const onClick = vi.fn();
    render(<Button variant="primary" loading loadingText="Signing in..." onClick={onClick}>Sign In</Button>);
    const b = screen.getByRole('button', { name: 'Signing in...' });
    expect((b as HTMLButtonElement).disabled).toBe(true);
    expect(b.getAttribute('aria-busy')).toBe('true');
    fireEvent.click(b);
    expect(onClick).not.toHaveBeenCalled();
  });
});

describe('Field', () => {
  it('labels the control and links the hint and the error', () => {
    render(<Field label="Password" hint="At least 12 characters" error="Too short"><Input type="password" /></Field>);
    const input = screen.getByLabelText('Password');
    const described = input.getAttribute('aria-describedby')!.split(' ').map(id => document.getElementById(id)?.textContent);
    expect(described).toEqual(['At least 12 characters', 'Too short']);
    expect(input.getAttribute('aria-invalid')).toBe('true');
  });

  it('keeps an id the control already has and marks optional fields', () => {
    render(<Field label="Phone" optional><Input id="phone" /></Field>);
    expect(screen.getByLabelText('Phone (optional)').id).toBe('phone');
    expect(screen.getByLabelText('Phone (optional)').getAttribute('aria-invalid')).toBeNull();
  });

  it('works with Select', () => {
    render(<Field label="Role"><Select defaultValue="b"><option value="a">A</option><option value="b">B</option></Select></Field>);
    expect((screen.getByLabelText('Role') as HTMLSelectElement).value).toBe('b');
  });
});

describe('Tabs', () => {
  const items = [
    { id: 'one', label: 'One', content: <p>Panel one</p> },
    { id: 'two', label: 'Two', content: <p>Panel two</p> },
    { id: 'three', label: 'Three', content: <p>Panel three</p> },
  ];

  it('has one tab stop; arrows, Home and End move selection and focus', () => {
    render(<Tabs label="Sections" items={items} />);
    const tabs = screen.getAllByRole('tab');
    expect(tabs.map(t => t.tabIndex)).toEqual([0, -1, -1]);
    expect(screen.getByRole('tabpanel').textContent).toBe('Panel one');

    fireEvent.keyDown(tabs[0], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(tabs[1]);
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('tabpanel').textContent).toBe('Panel two');

    fireEvent.keyDown(tabs[1], { key: 'End' });
    expect(document.activeElement).toBe(tabs[2]);
    fireEvent.keyDown(tabs[2], { key: 'ArrowRight' });
    expect(document.activeElement).toBe(tabs[0]);
    fireEvent.keyDown(tabs[0], { key: 'ArrowLeft' });
    expect(document.activeElement).toBe(tabs[2]);
    fireEvent.keyDown(tabs[2], { key: 'Home' });
    expect(document.activeElement).toBe(tabs[0]);
  });

  it('links each tab to its panel and hides the others', () => {
    render(<Tabs label="Sections" items={items} defaultValue="two" />);
    for (const tab of screen.getAllByRole('tab')) {
      const panel = document.getElementById(tab.getAttribute('aria-controls')!)!;
      expect(panel.getAttribute('aria-labelledby')).toBe(tab.id);
      expect(panel.hidden).toBe(tab.getAttribute('aria-selected') !== 'true');
    }
  });

  it('reports changes in controlled use', () => {
    const onChange = vi.fn();
    render(<Tabs label="Sections" items={items} value="one" onChange={onChange} />);
    fireEvent.click(screen.getByRole('tab', { name: 'Three' }));
    expect(onChange).toHaveBeenCalledWith('three');
  });
});

describe('DataTable', () => {
  type Row = { id: string; name: string; pct: number };
  const columns = [{ key: 'name', header: 'Medication' }, { key: 'pct', header: 'Taken (%)', numeric: true }];

  it('renders a captioned table with right-aligned numbers and a one-time highlight on new rows', () => {
    render(<DataTable caption="Adherence" columns={columns} rowKey={(r: Row) => r.id}
      rows={[{ id: 'a', name: 'Metformin', pct: 82 }, { id: 'b', name: 'Insulin', pct: 40 }]}
      emptyTitle="None" isNew={(r: Row) => r.id === 'b'} />);
    const table = screen.getByRole('table', { name: 'Adherence' });
    expect(screen.getByRole('region', { name: 'Adherence' }).tabIndex).toBe(0);
    expect(screen.getByRole('columnheader', { name: 'Taken (%)' }).className).toContain('is-numeric');
    expect(screen.getByRole('cell', { name: '82' }).className).toContain('is-numeric');
    const rows = table.querySelectorAll('tbody tr');
    expect(rows[0].className).not.toContain('ui-arrive');
    expect(rows[1].className).toContain('ui-arrive');
  });

  it('puts each row data attribute on its tr and leaves undefined ones off', () => {
    render(<DataTable caption="Queue" columns={columns} rowKey={(r: Row) => r.id}
      rows={[{ id: 'a', name: 'Metformin', pct: 82 }, { id: 'b', name: 'Insulin', pct: 40 }]} emptyTitle="None"
      rowData={(r: Row) => ({ 'data-flagged': r.id === 'a' ? 'true' : undefined })} />);
    const rows = screen.getByRole('table', { name: 'Queue' }).querySelectorAll('tbody tr');
    expect(rows[0].getAttribute('data-flagged')).toBe('true');
    expect(rows[1].hasAttribute('data-flagged')).toBe(false);
  });

  it('shows the empty state instead of an empty table', () => {
    render(<DataTable caption="Visits" columns={columns} rows={[] as Row[]} rowKey={r => r.id}
      emptyTitle="No visits scheduled." emptyDescription="Your care team books them." />);
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('No visits scheduled.')).toBeTruthy();
    expect(screen.getByText('Your care team books them.')).toBeTruthy();
  });
});

describe('Toast', () => {
  function Fire({ input }: { input: Parameters<ReturnType<typeof useToast>['show']>[0] }) {
    const { show } = useToast();
    useEffect(() => { show(input); }, []);
    return null;
  }

  it('confirmations leave on their own after 8 s, inside a polite live region', async () => {
    vi.useFakeTimers();
    try {
      render(<ToastProvider><Fire input={{ tone: 'success', title: 'Dose recorded' }} /></ToastProvider>);
      const toast = screen.getByText('Dose recorded');
      expect(toast.closest('[aria-live="polite"]')).toBeTruthy();
      await act(async () => { vi.advanceTimersByTime(7900); });
      expect(screen.queryByText('Dose recorded')).toBeTruthy();
      await act(async () => { vi.advanceTimersByTime(400); });
      expect(screen.queryByText('Dose recorded')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('errors are announced at once and stay until dismissed', async () => {
    vi.useFakeTimers();
    try {
      render(<ToastProvider><Fire input={{ tone: 'danger', title: 'Could not save' }} /></ToastProvider>);
      expect(screen.getByRole('alert').textContent).toContain('Could not save');
      await act(async () => { vi.advanceTimersByTime(60_000); });
      expect(screen.getByRole('alert')).toBeTruthy();
      fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }));
      await act(async () => { vi.advanceTimersByTime(300); });
      expect(screen.queryByRole('alert')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('pauses while hovered', async () => {
    vi.useFakeTimers();
    try {
      render(<ToastProvider><Fire input={{ title: 'Saved' }} /></ToastProvider>);
      fireEvent.mouseEnter(screen.getByText('Saved').closest('.ui-toast')!);
      await act(async () => { vi.advanceTimersByTime(20_000); });
      expect(screen.getByText('Saved')).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  it('useToast outside the provider is a clear error', () => {
    const Bad = () => { useToast(); return null; };
    vi.spyOn(console, 'error').mockImplementation(() => {});
    expect(() => render(<Bad />)).toThrow(/ToastProvider/);
  });
});
