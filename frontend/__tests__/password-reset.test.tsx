import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ResetPasswordRequestPage from '../app/reset-password/page';
import { ResetPasswordConfirm } from '../app/reset-password/confirm/ConfirmForm';
import { UnsubscribeForm } from '../app/notifications/unsubscribe/UnsubscribeForm';

const TOKEN = 'tok_0123456789abcdefghijklmnop';

function mockFetch(status: number, body: unknown) {
  const fetchMock = vi.fn(async () => new Response(JSON.stringify(body), { status }));
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('reset password request', () => {
  it('shows the generic message from the API', async () => {
    const fetchMock = mockFetch(202, { status: 'accepted', message: 'If an account uses this address, a link is on its way.' });
    render(<ResetPasswordRequestPage />);
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'a@mailbox.org' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    expect(await screen.findByRole('status')).toHaveProperty('textContent', 'If an account uses this address, a link is on its way.');
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/auth\/password-reset\/request$/);
    expect(JSON.parse(init.body as string)).toEqual({ email: 'a@mailbox.org' });
  });
});

describe('reset password confirm', () => {
  it('does not call the API until the button is pressed', async () => {
    const fetchMock = mockFetch(200, { status: 'password_updated', message: 'Your password is updated.' });
    render(<ResetPasswordConfirm token={TOKEN} />);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText(/New password/), { target: { value: 'a long password!' } });
    fireEvent.change(screen.getByLabelText('Repeat the new password'), { target: { value: 'a long password!' } });
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    await screen.findByRole('status');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/auth\/password-reset\/confirm$/);
    expect(JSON.parse(init.body as string)).toEqual({ token: TOKEN, new_password: 'a long password!' });
  });

  it('refuses a short password without calling the API', () => {
    const fetchMock = mockFetch(200, {});
    render(<ResetPasswordConfirm token={TOKEN} />);
    fireEvent.change(screen.getByLabelText(/New password/), { target: { value: 'short' } });
    fireEvent.change(screen.getByLabelText('Repeat the new password'), { target: { value: 'short' } });
    fireEvent.submit(screen.getByRole('form', { name: 'Choose a new password' }));
    expect(screen.getByRole('alert').textContent).toContain('at least 12 characters');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('shows the generic message for a used or expired link', async () => {
    mockFetch(400, { status: 'invalid_or_expired', message: 'This reset link is invalid or has expired. Ask for a new one.' });
    render(<ResetPasswordConfirm token={TOKEN} />);
    fireEvent.change(screen.getByLabelText(/New password/), { target: { value: 'a long password!' } });
    fireEvent.change(screen.getByLabelText('Repeat the new password'), { target: { value: 'a long password!' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set new password' }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('invalid or has expired'));
  });
});

describe('unsubscribe', () => {
  it('changes nothing until the button is pressed', async () => {
    const fetchMock = mockFetch(200, { status: 'unsubscribed', message: 'You will not get dose reminder emails any more.' });
    render(<UnsubscribeForm token={TOKEN} />);
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Unsubscribe' }));
    expect((await screen.findByRole('status')).textContent).toContain('dose reminder');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
