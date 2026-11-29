'use client';
import { useEffect, useState } from 'react';
import { Alert, Button, ButtonLink, Skeleton } from '../../../components/ui';
import { clearToken, onboardingCall, saveToken, SignupShell } from '../shared';

// Step 2: the link from the email lands here. Mail scanners open links on their own, so nothing is
// sent to the API until the person presses Verify. The token goes in the POST body, never in a request URL,
// so proxy and platform request logs do not see it.
export default function VerifyPage() {
  const [token, setToken] = useState<string | null>(null);
  const [state, setState] = useState<'idle' | 'busy' | 'verified' | 'invalid' | 'error'>('idle');

  useEffect(() => {
    setToken(new URLSearchParams(window.location.search).get('token') || '');
  }, []);

  async function verify() {
    if (!token) return;
    setState('busy');
    const { status } = await onboardingCall('/verify', { method: 'POST', body: JSON.stringify({ token }) });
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

  if (token === null) {
    return <SignupShell title="Verify your email"><Skeleton height={44} lines={2} label="Loading" /></SignupShell>;
  }

  if (state === 'verified') {
    return (
      <SignupShell title="Email verified">
        <p role="status">Your email is verified. Set a password to finish sign-up.</p>
        <ButtonLink href="/signup/complete" variant="primary" fullWidth>Continue</ButtonLink>
      </SignupShell>
    );
  }

  if (!token || state === 'invalid') {
    return (
      <SignupShell title="Verify your email">
        <Alert tone="danger">This link is invalid or has expired. Start again to get a new one.</Alert>
        <ButtonLink href="/signup" fullWidth>Start again</ButtonLink>
      </SignupShell>
    );
  }

  return (
    <SignupShell title="Verify your email">
      <p>Press Verify to confirm this email address.</p>
      {state === 'error' && <Alert tone="danger">Could not reach the server. Try again.</Alert>}
      <Button variant="primary" fullWidth onClick={verify} loading={state === 'busy'} loadingText="Verifying...">
        Verify
      </Button>
    </SignupShell>
  );
}
