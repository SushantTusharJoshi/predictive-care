'use client';
import { useState } from 'react';
import { postPublic } from '../../lib/publicApi';

// Ask for a reset link. The API answers the same way for every address, so this page does too.
export default function ResetPasswordRequestPage() {
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const { data } = await postPublic('/auth/password-reset/request', { email });
      setMessage(data?.message || 'If an account uses this address, a reset link is on its way.');
    } catch {
      setError('Could not reach the server. Try again in a moment.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <div className="card" style={{ width: 400 }}>
        <div style={{ fontSize: 24, fontWeight: 700, marginBottom: 4, textAlign: 'center' }}><span style={{ color: 'var(--accent)' }}>Predictive</span>Care</div>
        <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 8 }}>Reset your password</h1>
        {message ? (
          <p role="status" style={{ fontSize: 14 }}>{message}</p>
        ) : (
          <form onSubmit={submit} aria-label="Request a password reset"
                style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <label htmlFor="reset-email" style={{ fontSize: 13 }}>Email address</label>
            <input id="reset-email" name="email" type="email" autoComplete="email" required
                   value={email} onChange={e => setEmail(e.target.value)} />
            {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? 'Sending...' : 'Send reset link'}
            </button>
          </form>
        )}
        <p style={{ marginTop: 16, fontSize: 13 }}><a href="/">Back to sign in</a></p>
      </div>
    </main>
  );
}
