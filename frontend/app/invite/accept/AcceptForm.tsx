'use client';
import { useState } from 'react';
import { postPublic } from '../../../lib/publicApi';

export const MIN_PASSWORD_LEN = 12;
const INVALID = 'This invitation is invalid or has expired. Ask your administrator for a new one.';

// Opening the emailed link calls nothing: the token is only sent when the person presses the button,
// so a mail scanner that fetches the link cannot use the invitation up.
export function AcceptInviteForm({ token }: { token: string }) {
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState<{ username: string; role: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    if (password.length < MIN_PASSWORD_LEN) { setError(`Use at least ${MIN_PASSWORD_LEN} characters.`); return; }
    if (new TextEncoder().encode(password).length > 72) { setError('Use at most 72 characters.'); return; }
    if (password !== repeat) { setError('The two passwords do not match.'); return; }
    setBusy(true);
    try {
      const { status, data } = await postPublic('/staff/invites/accept', { token, password });
      if (status === 200 && data?.username) setDone({ username: data.username, role: data.role });
      else if (status === 422) setError(data?.message || `Use at least ${MIN_PASSWORD_LEN} characters.`);
      else if (status === 429) setError('Too many attempts. Try again later.');
      else if (status === 400) setError(data?.message || INVALID);
      else setError('Invitations are unavailable right now. Try again later.');
    } catch {
      setError('Could not reach the server. Try again in a moment.');
    } finally {
      setBusy(false);
    }
  }

  if (!token) {
    return <p role="alert">This page needs the link from your invitation email. Ask your administrator for one.</p>;
  }
  if (done) {
    return (
      <div role="status">
        <p style={{ marginBottom: 12 }}>
          Your {done.role} account is ready. Sign in with <span data-testid="invite-username">{done.username}</span> and
          the password you chose.
        </p>
        <a href="/" className="btn btn-primary" style={{ display: 'block', textAlign: 'center' }}>Sign in</a>
      </div>
    );
  }
  return (
    <form onSubmit={submit} aria-label="Accept invitation" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <label htmlFor="invite-password" style={{ fontSize: 13, color: 'var(--tx2)' }}>
        Password (at least {MIN_PASSWORD_LEN} characters)
      </label>
      <input id="invite-password" type="password" autoComplete="new-password" required
             value={password} onChange={e => setPassword(e.target.value)} />
      <label htmlFor="invite-repeat" style={{ fontSize: 13, color: 'var(--tx2)' }}>Repeat the password</label>
      <input id="invite-repeat" type="password" autoComplete="new-password" required
             value={repeat} onChange={e => setRepeat(e.target.value)} />
      {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
      <button type="submit" className="btn btn-primary" disabled={busy}>
        {busy ? 'Creating account...' : 'Create account'}
      </button>
    </form>
  );
}
