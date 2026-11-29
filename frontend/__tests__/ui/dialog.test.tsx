import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { Button, ConfirmDialog, Dialog, Field, Input } from '../../components/ui';

// Dialog: focus moves in, stays in (Tab wraps both ways, stray focus is pulled back), Escape closes, focus
// returns to the opener, and the page behind does not scroll.

function Harness({ onClose = () => {} }: { onClose?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button type="button" onClick={() => setOpen(true)}>Open</button>
      <button type="button">Outside</button>
      <Dialog open={open} onClose={() => { onClose(); setOpen(false); }} title="Edit visit"
        footer={<Button variant="primary">Save</Button>}>
        <Field label="Date"><Input /></Field>
      </Dialog>
    </div>
  );
}

function openDialog(onClose?: () => void) {
  render(<Harness onClose={onClose} />);
  const opener = screen.getByRole('button', { name: 'Open' });
  opener.focus();
  fireEvent.click(opener);
  return { opener, dialog: screen.getByRole('dialog', { name: 'Edit visit' }) };
}

describe('Dialog', () => {
  it('is a named modal and moves focus inside on open', () => {
    const { dialog } = openDialog();
    expect(dialog.getAttribute('aria-modal')).toBe('true');
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.body.style.overflow).toBe('hidden');
  });

  it('traps Tab: from the last control to the first, and Shift+Tab from the first to the last', () => {
    const { dialog } = openDialog();
    const close = screen.getByRole('button', { name: 'Close' });
    const save = screen.getByRole('button', { name: 'Save' });

    save.focus();
    fireEvent.keyDown(save, { key: 'Tab' });
    expect(document.activeElement).toBe(close);

    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(save);
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it('pulls focus back in when it lands outside', () => {
    const { dialog } = openDialog();
    screen.getByRole('button', { name: 'Outside' }).focus();
    expect(dialog.contains(document.activeElement)).toBe(true);
  });

  it('closes on Escape and returns focus to the opener', () => {
    const onClose = vi.fn();
    const { opener } = openDialog(onClose);
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(opener);
    expect(document.body.style.overflow).toBe('');
  });

  it('closes on a backdrop click', () => {
    const onClose = vi.fn();
    openDialog(onClose);
    fireEvent.mouseDown(document.querySelector('.ui-dialog-backdrop')!);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe('ConfirmDialog', () => {
  function renderConfirm() {
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    render(<ConfirmDialog open title="Revoke invitation?" message="The link stops working at once."
      confirmLabel="Revoke invitation" onConfirm={onConfirm} onCancel={onCancel} />);
    return { onConfirm, onCancel };
  }

  it('is an alertdialog that opens on Cancel, with the action named on the danger button', () => {
    renderConfirm();
    const dialog = screen.getByRole('alertdialog', { name: 'Revoke invitation?' });
    expect(dialog.getAttribute('aria-describedby')).toBeTruthy();
    expect(document.getElementById(dialog.getAttribute('aria-describedby')!)?.textContent)
      .toBe('The link stops working at once.');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('button', { name: 'Revoke invitation' }).className).toContain('ui-button--danger');
  });

  it('confirms only on the confirm button, and a backdrop click does not close it', () => {
    const { onConfirm, onCancel } = renderConfirm();
    fireEvent.mouseDown(document.querySelector('.ui-dialog-backdrop')!);
    expect(onCancel).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Revoke invitation' }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('traps focus too', () => {
    renderConfirm();
    const confirm = screen.getByRole('button', { name: 'Revoke invitation' });
    confirm.focus();
    fireEvent.keyDown(confirm, { key: 'Tab' });
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }));
  });
});
