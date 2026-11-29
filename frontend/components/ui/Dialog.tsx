'use client';
import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { Button } from './Button';
import { Icon } from './icons';
import { cx } from './cx';

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), '
  + 'textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function focusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(el => !el.closest('[hidden]'));
}

type DialogProps = {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  // the element to focus on open; the first focusable control otherwise
  initialFocus?: RefObject<HTMLElement | null>;
  role?: 'dialog' | 'alertdialog';
  // a click on the backdrop closes the dialog unless this is false
  dismissable?: boolean;
};

// A modal dialog. While open: focus moves in and stays in (Tab and Shift+Tab wrap), Escape closes, the page
// behind does not scroll, and on close focus returns to the control that opened it.
export function Dialog({ open, onClose, title, description, children, footer, initialFocus, role = 'dialog',
  dismissable = true }: DialogProps) {
  const titleId = useId();
  const descId = useId();
  const panel = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const root = panel.current!;
    (initialFocus?.current ?? focusables(root)[0] ?? root).focus();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    // focus that lands outside (a click through, a screen reader jump) is pulled back in
    const keepInside = (e: FocusEvent) => {
      if (!root.contains(e.target as Node)) (focusables(root)[0] ?? root).focus();
    };
    document.addEventListener('focusin', keepInside);
    return () => {
      document.removeEventListener('focusin', keepInside);
      document.body.style.overflow = overflow;
      opener?.focus?.();
    };
  }, [open]);

  if (!open || typeof document === 'undefined') return null;

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onCloseRef.current();
      return;
    }
    if (e.key !== 'Tab') return;
    const items = focusables(panel.current!);
    if (items.length === 0) { e.preventDefault(); return; }
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  return createPortal(
    <div className="ui-dialog-backdrop" onMouseDown={e => { if (dismissable && e.target === e.currentTarget) onClose(); }}>
      <div ref={panel} role={role} aria-modal="true" aria-labelledby={titleId}
        aria-describedby={description ? descId : undefined} tabIndex={-1}
        className={cx('ui-dialog', role === 'alertdialog' && 'ui-dialog--alert')} onKeyDown={onKeyDown}>
        <div className="ui-dialog__header">
          <h2 id={titleId} className="ui-dialog__title">{title}</h2>
          <button type="button" className="ui-icon-button" onClick={onClose} aria-label="Close">
            <Icon name="x" size={20} />
          </button>
        </div>
        {description && <p id={descId} className="ui-dialog__description">{description}</p>}
        {children && <div className="ui-dialog__body">{children}</div>}
        {footer && <div className="ui-dialog__footer">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}

// Asks before a destructive or hard-to-undo action. It opens on Cancel, so Enter never confirms by accident,
// names the action on the confirm button ("Revoke invitation", not "OK"), and a backdrop click does not close it.
export function ConfirmDialog({ open, title, message, confirmLabel, cancelLabel = 'Cancel', onConfirm, onCancel,
  loading = false, tone = 'danger' }:
  { open: boolean; title: ReactNode; message: ReactNode; confirmLabel: string; cancelLabel?: string;
    onConfirm: () => void; onCancel: () => void; loading?: boolean; tone?: 'danger' | 'primary' }) {
  const cancel = useRef<HTMLButtonElement>(null);
  return (
    <Dialog open={open} onClose={onCancel} title={title} description={message} role="alertdialog"
      initialFocus={cancel} dismissable={false}
      footer={(
        <>
          <Button ref={cancel} variant="secondary" onClick={onCancel} disabled={loading}>{cancelLabel}</Button>
          <Button variant={tone} onClick={onConfirm} loading={loading}>{confirmLabel}</Button>
        </>
      )} />
  );
}
