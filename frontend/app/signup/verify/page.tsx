'use client';
import { useEffect, useState } from 'react';
import { clearToken, onboardingCall, saveToken, SignupShell } from '../shared';

// Step 2: the link from the email lands here. Mail scanners open links on their own, so nothing is
// sent to the API until the person presses Verify.
export default function VerifyPage() {
  const [token, setToken] = useState<string | null>(null);
  const [state, setState] = useState<'idle' | 'busy' | 'verified' | 'invalid' | 'error'>('idle');

  useEffect(() => {
    setToken(new URLSearchParams(window.location.search).get('token') || '');
  }, []);

  async function verify() {
    if (!token) return;
    setState('busy');
    const { status } = await onboardingCall(`/verify?token=${encodeURIComponent(token)}`);
    if (status === 200) {
      saveToken(token);
      // keep the used token out of the address bar and history
      window.history.replaceState(null, '', window.location.pathname);
      setState('verified');
    } else if (status === 400 || status === 422) {
      clearToken();
      setState('invalid');
    } else {
      setState('error');
    }
  }

  if (token === null) return <SignupShell title="Verify your email"><p>Loading...</p></SignupShell>;

  if (state === 'verified') {
    return (
      <SignupShell title="Email verified">
        <p role="status" style={{ color: 'var(--tx2)', marginBottom: 16 }}>
          Your email is verified. Set a password to finish sign-up.
        </p>
        <a href="/signup/complete" className="btn btn-primary" style={{ display: 'block', textAlign: 'center' }}>
          Continue
        </a>
      </SignupShell>
    );
  }

  if (!token || state === 'invalid') {
    return (
      <SignupShell title="Verify your email">
        <p role="alert" style={{ color: 'var(--red)', marginBottom: 16 }}>
          This link is invalid or has expired. Start again to get a new one.
        </p>
        <a href="/signup" className="btn btn-secondary" style={{ display: 'block', textAlign: 'center' }}>
          Start again
        </a>
      </SignupShell>
    );
  }

  return (
    <SignupShell title="Verify your email">
      <p style={{ color: 'var(--tx2)', marginBottom: 16 }}>Press Verify to confirm this email address.</p>
      {state === 'error' && (
        <p role="alert" style={{ color: 'var(--red)', fontSize: 13, marginBottom: 12 }}>
          Could not reach the server. Try again.
        </p>
      )}
      <button type="button" className="btn btn-primary" style={{ width: '100%' }}
              onClick={verify} disabled={state === 'busy'}>
        {state === 'busy' ? 'Verifying...' : 'Verify'}
      </button>
    </SignupShell>
  );
}
