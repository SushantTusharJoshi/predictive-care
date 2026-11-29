import Link from 'next/link';
import type { ComponentProps } from 'react';
import { Icon, type IconName } from './icons';
import type { ButtonVariant } from './Button';
import { cx } from './cx';

// A link that looks like a button, for actions that go to another page ("Open the approval queue").
// It stays a link for screen readers and keeps middle-click and open-in-new-tab. Not for actions that
// change data: those are a Button.
export function ButtonLink({ variant = 'secondary', icon, fullWidth, className, children, ...rest }:
  ComponentProps<typeof Link> & { variant?: Exclude<ButtonVariant, 'danger'>; icon?: IconName; fullWidth?: boolean }) {
  return (
    <Link className={cx('ui-button', `ui-button--${variant}`, 'ui-button-link', fullWidth && 'ui-button--full', className)}
      {...rest}>
      {icon && <Icon name={icon} size={18} />}
      {children}
    </Link>
  );
}
