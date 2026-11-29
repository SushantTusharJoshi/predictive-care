import type { ReactNode } from 'react';
import { Icon } from './icons';
import { cx } from './cx';

export type DateParts = { day: string; month: string; year: string };
export const EMPTY_DATE: DateParts = { day: '', month: '', year: '' };

// 'YYYY-MM-DD' from the three boxes, '' when all are empty, null when only some are filled or a box is not a
// number (day and month 1 or 2 digits, year 4). Whether the date exists is for the caller to check.
export function datePartsToIso({ day, month, year }: DateParts): string | null {
  const d = day.trim(), m = month.trim(), y = year.trim();
  if (!d && !m && !y) return '';
  if (!/^\d{1,2}$/.test(d) || !/^\d{1,2}$/.test(m) || !/^\d{4}$/.test(y)) return null;
  return `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}`;
}

// A memorable date (date of birth) as day, month and year boxes under one legend, not a picker: easier to type
// and to correct, and screen readers name each box. The hint belongs to the group; the error is tied to each box
// with aria-describedby, and every box is marked invalid while there is one. The day box has the id `${id}-day`,
// so an error summary can link to it. `autoCompletePrefix` "bday" lets browsers fill a date of birth.
export function DateInput({ id, legend, hint, error, optional, value, onChange, autoCompletePrefix, className }:
  { id: string; legend: ReactNode; hint?: ReactNode; error?: ReactNode; optional?: boolean; value: DateParts;
    onChange: (next: DateParts) => void; autoCompletePrefix?: 'bday'; className?: string }) {
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const part = (key: keyof DateParts, label: string, size: 'sm' | 'lg', max: number) => {
    const partId = `${id}-${key}`;
    return (
      <div className={cx('ui-date__part', `ui-date__part--${size}`)}>
        <label htmlFor={partId} className="ui-date__label">{label}</label>
        <input id={partId} className="ui-input" inputMode="numeric"
          autoComplete={autoCompletePrefix ? `${autoCompletePrefix}-${key}` : 'off'} maxLength={max}
          value={value[key]} aria-invalid={error ? true : undefined} aria-describedby={errorId}
          onChange={e => onChange({ ...value, [key]: e.target.value })} />
      </div>
    );
  };
  return (
    <fieldset className={cx('ui-fieldset', 'ui-date', className)} aria-describedby={hintId}>
      <legend className="ui-fieldset__legend">
        {legend}
        {optional && <>{' '}<span className="ui-field__optional">(optional)</span></>}
      </legend>
      {hint && <p id={hintId} className="ui-field__hint">{hint}</p>}
      {error && (
        <p id={errorId} className="ui-field__error">
          <Icon name="alert-octagon" size={18} />
          <span>{error}</span>
        </p>
      )}
      <div className="ui-date__parts">
        {part('day', 'Day', 'sm', 2)}
        {part('month', 'Month', 'sm', 2)}
        {part('year', 'Year', 'lg', 4)}
      </div>
    </fieldset>
  );
}
