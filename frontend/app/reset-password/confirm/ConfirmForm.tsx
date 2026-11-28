'use client';
import { useState } from 'react';
import { postPublic } from '../../../lib/publicApi';

const MIN_LENGTH = 12;

// Opening the emailed link calls nothing: the token is only sent when the person presses the button,
// so a mail scanner that fetches the link cannot use it up.
export function ResetPasswordConfirm({ token }: { token: string }) {
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    if (password.length < MIN_LENGTH) { setError(`Use at least ${MIN_LENGTH} characters.`); return; }
    if (password !== repeat) { setError('The two passwords do not match.'); return; }
    setBusy(true);
    try {
      const { status, data } = await postPublic('/auth/password-reset/confirm', { token, new_password: password });
      if (status === 200) setDone(data?.message || 'Your password is updated.');
      else setError(data?.message || 'This reset link is invalid or has expired. Ask for a new one.');
    } catch {
      setError('Could not reach the server. Try again in a moment.');
    } finally {
      setBusy(false);
    }
  }

  if (!token) {
    return <p role="alert">This page needs the link from your reset email. <a href="/reset-password">Ask for a new one</a>.</p>;
  }
  if (done) {
    return <p role="status">{done} <a href="/">Sign in</a></p>;
  }
  return (
    <form onSubmit={submit} aria-label="Choose a new password" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <label htmlFor="new-password" style={{ fontSize: 13 }}>New password (at least {MIN_LENGTH} characters)</label>
      <input id="new-password" type="password" autoComplete="new-password" required minLength={MIN_LENGTH}
             value={password} onChange={e => setPassword(e.target.value)} />
      <label htmlFor="repeat-password" style={{ fontSize: 13 }}>Repeat the new password</label>
      <input id="repeat-password" type="password" autoComplete="new-password" required minLength={MIN_LENGTH}
             value={repeat} onChange={e => setRepeat(e.target.value)} />
      {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? 'Saving...' : 'Set new password'}
      </button>
    </form>
  );
}
