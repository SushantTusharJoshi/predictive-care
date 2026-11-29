import type { ComponentPropsWithRef, ReactNode } from 'react';
import { Icon, type IconName } from './icons';
import { cx } from './cx';

export type ButtonVariant = 'primary' | 'secondary' | 'danger' | 'ghost';

type ButtonProps = ComponentPropsWithRef<'button'> & {
  variant?: ButtonVariant;
  // shows a spinner, disables the button and sets aria-busy; `loadingText` replaces the label meanwhile
  loading?: boolean;
  loadingText?: ReactNode;
  icon?: IconName;
  fullWidth?: boolean;
};

// Every button is at least 44 px tall. One primary button per view; danger only for actions that remove or
// stop something, behind a ConfirmDialog. type defaults to "button": pass type="submit" in a form.
export function Button({ variant = 'secondary', loading = false, loadingText, icon, fullWidth, className,
  type = 'button', disabled, children, ...rest }: ButtonProps) {
  return (
    <button type={type} className={cx('ui-button', `ui-button--${variant}`, fullWidth && 'ui-button--full', className)}
      disabled={disabled || loading} aria-busy={loading || undefined} {...rest}>
      {loading ? <Icon name="spinner" size={18} className="ui-spin" /> : icon && <Icon name={icon} size={18} />}
      {loading && loadingText ? loadingText : children}
    </button>
  );
}
