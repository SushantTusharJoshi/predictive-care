import { Children, cloneElement, isValidElement, useId, type ComponentPropsWithRef, type ReactElement, type ReactNode } from 'react';
import { Icon } from './icons';
import { cx } from './cx';

type ControlProps = { id?: string; 'aria-describedby'?: string; 'aria-invalid'?: boolean; required?: boolean };

// A form control with its visible label, an optional hint and an error. The control is the one child; Field
// gives it an id (unless it has one), links the hint and error with aria-describedby and marks it invalid while
// there is an error. Fields are required unless marked `optional`, which adds "(optional)" to the label.
export function Field({ label, hint, error, optional, children, className }:
  { label: ReactNode; hint?: ReactNode; error?: ReactNode; optional?: boolean; children: ReactElement<ControlProps>;
    className?: string }) {
  const auto = useId();
  const child = Children.only(children);
  const id = (isValidElement(child) && child.props.id) || `field-${auto}`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [child.props['aria-describedby'], hintId, errorId].filter(Boolean).join(' ') || undefined;
  return (
    <div className={cx('ui-field', className)}>
      <label htmlFor={id} className="ui-field__label">
        {label}
        {optional && <span className="ui-field__optional"> (optional)</span>}
      </label>
      {hint && <p id={hintId} className="ui-field__hint">{hint}</p>}
      {cloneElement(child, { id, 'aria-describedby': describedBy, 'aria-invalid': error ? true : child.props['aria-invalid'] })}
      {error && (
        <p id={errorId} className="ui-field__error">
          <Icon name="alert-octagon" size={18} />
          <span>{error}</span>
        </p>
      )}
    </div>
  );
}

export function Input({ className, ...rest }: ComponentPropsWithRef<'input'>) {
  return <input className={cx('ui-input', className)} {...rest} />;
}

// A native select (keyboard, screen reader and mobile pickers come for free) with the app's styling.
export function Select({ className, children, ...rest }: ComponentPropsWithRef<'select'>) {
  return (
    <span className={cx('ui-select', className)}>
      <select className="ui-select__control" {...rest}>{children}</select>
      <Icon name="chevron-down" size={18} className="ui-select__chevron" />
    </span>
  );
}
