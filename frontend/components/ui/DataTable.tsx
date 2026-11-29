import { useId, type CSSProperties, type ReactNode } from 'react';
import { EmptyState } from './EmptyState';
import { cx } from './cx';

export type Column<T> = {
  key: string;
  header: ReactNode;
  // the cell content; row[key] as text otherwise
  render?: (row: T) => ReactNode;
  // numbers: right-aligned with tabular figures so digits line up
  numeric?: boolean;
  // a phone-friendly minimum width for the column
  minWidth?: number;
  // the cell that names the row (usually the first): a <th scope="row"> so screen readers announce it per cell
  rowHeader?: boolean;
};

type DataTableProps<T> = {
  // names the table for screen readers; shown above it unless captionHidden
  caption: ReactNode;
  captionHidden?: boolean;
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  // shown instead of the table when there are no rows
  emptyTitle: ReactNode;
  emptyDescription?: ReactNode;
  // rows that just arrived get a one-time highlight that fades out
  isNew?: (row: T) => boolean;
  // data attributes for a row's <tr> (a state the row is in, such as data-flagged="true"); undefined values are left off
  rowData?: (row: T) => Record<`data-${string}`, string | undefined>;
  // the table scrolls inside this height with its header row pinned; null lets it grow with the page
  maxHeight?: CSSProperties['maxHeight'] | null;
} & Record<`data-${string}`, string>;

// Rows of records with a sticky header, zebra rows and right-aligned numbers. On a narrow screen the table
// scrolls sideways inside its own box (keyboard-scrollable: the box takes focus) instead of the whole page.
export function DataTable<T>({ caption, captionHidden, columns, rows, rowKey, emptyTitle, emptyDescription, isNew,
  rowData, maxHeight = 'min(70vh, 640px)', ...data }: DataTableProps<T>) {
  const captionId = useId();
  if (rows.length === 0) {
    return (
      <div className="ui-table-empty" {...data}>
        {!captionHidden && <p className="ui-table__caption">{caption}</p>}
        <EmptyState title={emptyTitle} description={emptyDescription} />
      </div>
    );
  }
  return (
    <div className="ui-table-wrap" role="region" aria-labelledby={captionId} tabIndex={0}
      style={{ maxHeight: maxHeight ?? undefined }} {...data}>
      <table className="ui-table">
        <caption id={captionId} className={captionHidden ? 'sr-only' : 'ui-table__caption'}>{caption}</caption>
        <thead>
          <tr>
            {columns.map(c => (
              <th key={c.key} scope="col" className={cx(c.numeric && 'is-numeric')}
                style={c.minWidth ? { minWidth: c.minWidth } : undefined}>{c.header}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr key={rowKey(row)} className={cx(isNew?.(row) && 'ui-arrive')} {...rowData?.(row)}>
              {columns.map(c => {
                const Cell = c.rowHeader ? 'th' : 'td';
                return (
                  <Cell key={c.key} scope={c.rowHeader ? 'row' : undefined} className={cx(c.numeric && 'is-numeric')}>
                    {c.render ? c.render(row) : String((row as Record<string, unknown>)[c.key] ?? '')}
                  </Cell>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
