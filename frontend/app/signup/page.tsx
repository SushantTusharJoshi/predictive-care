'use client';
import { useState } from 'react';
import { onboardingCall, SignupShell } from './shared';

// New patient sign-up, step 1: ask for an email. The answer is the same whether or not the address
// already has an account. With EMAIL_PROVIDER=console no mail is sent, so the API returns the link
// and this page shows it (demo mode).
export default function SignupPage() {
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sent, setSent] = useState<{ message: string; link?: string } | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setLoading(true);
    setError('');
    const { status, body } = await onboardingCall('/start', {
      method: 'POST', body: JSON.stringify({ email: email.trim() }),
    });
    setLoading(false);
    if (status === 202) {
      setSent({ message: body.message || 'Check your email for a verification link.', link: body.verification_link });
    } else if (status === 422) {
      setError('Enter a valid email address.');
    } else if (status === 429) {
      setError('Too many requests. Try again later.');
    } else {
      setError(body.message || 'Sign-up is unavailable right now. Try again later.');
    }
  }

  if (sent) {
    return (
      <SignupShell title="Check your email">
        <p role="status" style={{ color: 'var(--tx2)', lineHeight: 1.5 }}>{sent.message}</p>
        <p style={{ color: 'var(--tx3)', fontSize: 13, marginTop: 8 }}>
          The link works once and expires in 30 minutes.
        </p>
        {sent.link && (
          <div style={{ marginTop: 16, padding: 12, border: '1px dashed var(--yellow)', borderRadius: 8 }}>
            <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--yellow)', marginBottom: 6 }}>Demo mode</div>
            <p style={{ fontSize: 13, color: 'var(--tx2)', marginBottom: 8 }}>
              This deployment does not send email (EMAIL_PROVIDER=console), so the verification link is shown here.
            </p>
            <a href={sent.link} style={{ color: 'var(--accent)', wordBreak: 'break-all', fontSize: 13 }}>
              Open the verification link
            </a>
          </div>
        )}
      </SignupShell>
    );
  }

  return (
    <SignupShell title="New patient? Sign up">
      <form onSubmit={submit} aria-label="Sign up" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <label htmlFor="signup-email" style={{ fontSize: 13, color: 'var(--tx2)' }}>Email address</label>
        <input id="signup-email" name="email" type="email" autoComplete="email" required
               value={email} onChange={e => setEmail(e.target.value)} />
        {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
        <button type="submit" className="btn btn-primary" disabled={loading || !email.trim()}>
          {loading ? 'Sending...' : 'Send verification link'}
        </button>
      </form>
    </SignupShell>
  );
}
