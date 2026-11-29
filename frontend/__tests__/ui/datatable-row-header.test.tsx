import { describe, expect, it } from 'vitest';
import { render, within } from '@testing-library/react';
import { DataTable } from '../../components/ui';
import { expectNoAxeViolations } from '../helpers/axe';

// Column.rowHeader makes that cell a <th scope="row">; columns without it stay plain cells, as before.
describe('DataTable row headers', () => {
  const rows = [{ id: 'a', name: 'Metformin', late: 12 }, { id: 'b', name: 'Lisinopril', late: 3 }];

  it('renders the naming cell as a row header and keeps the rest as cells', async () => {
    const view = render(
      <DataTable caption="Late refills" rows={rows} rowKey={r => r.id} emptyTitle="None"
        columns={[{ key: 'name', header: 'Medication', rowHeader: true }, { key: 'late', header: 'Late', numeric: true }]} />,
    );
    const table = view.getByRole('table', { name: 'Late refills' });
    const headers = within(table).getAllByRole('rowheader');
    expect(headers.map(h => h.textContent)).toEqual(['Metformin', 'Lisinopril']);
    expect(headers.every(h => h.getAttribute('scope') === 'row')).toBe(true);
    expect(within(table).getAllByRole('cell').map(c => c.className)).toEqual(['is-numeric', 'is-numeric']);
    await expectNoAxeViolations(view.container);
  });

  it('keeps every body cell a td when no column asks for a row header', () => {
    const view = render(
      <DataTable caption="Late refills" rows={rows} rowKey={r => r.id} emptyTitle="None"
        columns={[{ key: 'name', header: 'Medication' }, { key: 'late', header: 'Late', numeric: true }]} />,
    );
    expect(view.container.querySelectorAll('tbody th')).toHaveLength(0);
    expect(view.container.querySelectorAll('tbody td')).toHaveLength(4);
  });
});
