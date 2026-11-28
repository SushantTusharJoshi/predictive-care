'use client';
import { useState } from 'react';
import { postPublic } from '../../../lib/publicApi';

// The unsubscribe link only opens this page; the change is made when the person presses the button,
// so a mail scanner that fetches the link changes nothing.
export function UnsubscribeForm({ token }: { token: string }) {
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setBusy(true);
    setError('');
    try {
      const { status, data } = await postPublic('/notifications/unsubscribe', { token });
      if (status === 200) setMessage(data?.message || 'You are unsubscribed.');
      else setError(data?.message || 'This unsubscribe link is not valid.');
    } catch {
      setError('Could not reach the server. Try again in a moment.');
    } finally {
      setBusy(false);
    }
  }

  if (!token) return <p role="alert">This page needs the link from a PredictiveCare email.</p>;
  if (message) return <p role="status">{message} You can change this any time on <a href="/notifications">Email notifications</a>.</p>;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <p>Stop these reminder emails?</p>
      {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
      <button type="button" className="btn btn-primary" onClick={confirm} disabled={busy}>
        {busy ? 'Saving...' : 'Unsubscribe'}
      </button>
    </div>
  );
}
