import { describe, expect, it } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { DateInput, datePartsToIso, EMPTY_DATE, ErrorSummary, Field, Input, type DateParts } from '../../components/ui';
import { expectNoAxeViolations } from '../helpers/axe';

describe('ErrorSummary', () => {
  function Form({ errors, focusKey }: { errors: { field?: string; message: string }[]; focusKey?: number }) {
    return (
      <main>
        {errors.length > 0 && <ErrorSummary errors={errors} focusKey={focusKey} />}
        <Field label="Email address" error={errors[0]?.field ? errors[0].message : undefined}>
          <Input id="email" />
        </Field>
      </main>
    );
  }

  it('lists each problem, links it to its field, takes focus and adds "Error: " to the title', async () => {
    document.title = 'Sign up | PredictiveCare';
    const errors = [{ field: 'email', message: 'Enter your email address.' }, { message: 'Try again later.' }];
    const { container, rerender } = render(<Form errors={errors} focusKey={1} />);
    const summary = screen.getByRole('alert', { name: 'There is a problem' });
    expect(document.activeElement).toBe(summary);
    expect(document.title).toBe('Error: Sign up | PredictiveCare');
    const link = within(summary).getByRole('link', { name: 'Enter your email address.' });
    expect(link.getAttribute('href')).toBe('#email');
    expect(within(summary).getByText('Try again later.').closest('a')).toBeNull();
    await expectNoAxeViolations(container);

    fireEvent.click(link);
    expect(document.activeElement).toBe(screen.getByLabelText('Email address'));

    // a second failed submit moves focus back to the summary; the prefix is never doubled
    rerender(<Form errors={errors} focusKey={2} />);
    expect(document.activeElement).toBe(summary);
    expect(document.title).toBe('Error: Sign up | PredictiveCare');

    rerender(<Form errors={[]} />);
    expect(document.title).toBe('Sign up | PredictiveCare');
  });
});

describe('DateInput', () => {
  it('joins the three boxes into an ISO date, or says the parts do not make one', () => {
    expect(datePartsToIso(EMPTY_DATE)).toBe('');
    expect(datePartsToIso({ day: '7', month: '3', year: '1980' })).toBe('1980-03-07');
    expect(datePartsToIso({ day: ' 27 ', month: '12', year: '1980' })).toBe('1980-12-27');
    expect(datePartsToIso({ day: '7', month: '', year: '1980' })).toBeNull();
    expect(datePartsToIso({ day: '7', month: '3', year: '80' })).toBeNull();
    expect(datePartsToIso({ day: 'x', month: '3', year: '1980' })).toBeNull();
  });

  function Harness({ error }: { error?: string }) {
    const [value, setValue] = useState<DateParts>(EMPTY_DATE);
    return (
      <main>
        <DateInput id="dob" legend="Date of birth" optional hint="For example, 27 3 1980." error={error}
          autoCompletePrefix="bday" value={value} onChange={setValue} />
        <output>{datePartsToIso(value)}</output>
      </main>
    );
  }

  it('names the group and each box, starts empty, and ties an error to every box', async () => {
    const { container, rerender } = render(<Harness />);
    const group = screen.getByRole('group', { name: 'Date of birth (optional)' });
    const day = within(group).getByLabelText('Day') as HTMLInputElement;
    expect(day.id).toBe('dob-day');
    expect(day.value).toBe('');
    expect(day.getAttribute('autocomplete')).toBe('bday-day');
    expect(day.getAttribute('inputmode')).toBe('numeric');
    fireEvent.change(day, { target: { value: '7' } });
    fireEvent.change(within(group).getByLabelText('Month'), { target: { value: '3' } });
    fireEvent.change(within(group).getByLabelText('Year'), { target: { value: '1980' } });
    expect(container.querySelector('output')!.textContent).toBe('1980-03-07');
    await expectNoAxeViolations(container);

    rerender(<Harness error="Date of birth cannot be in the future." />);
    for (const part of ['Day', 'Month', 'Year']) {
      const box = within(group).getByLabelText(part);
      expect(box.getAttribute('aria-invalid')).toBe('true');
      expect(document.getElementById(box.getAttribute('aria-describedby')!)!.textContent)
        .toBe('Date of birth cannot be in the future.');
    }
    // the typed values stay after an error
    expect((within(group).getByLabelText('Year') as HTMLInputElement).value).toBe('1980');
    await expectNoAxeViolations(container);
  });
});
