'use client';
import { useEffect, useState } from 'react';
import { apiBase, login as storeLogin } from '../../../lib/api';
import { homeFor } from '../../../lib/roles';
import { resetMe } from '../../../lib/session';
import {
  clearToken, MIN_PASSWORD_LEN, onboardingCall, PATIENT_HOME_PATH, PORTAL_LOGIN_PATH, readToken, SignupShell,
} from '../shared';

// Step 3: set the password for the new patient login. The API links one existing synthetic patient
// and returns its MRN and the login username (the verified email). The page then signs the patient in
// with that username and password, so the button opens the portal's patient home (/portal/patient).
async function signIn(username: string, password: string): Promise<string | null> {
  try {
    const r = await fetch(`${apiBase()}/auth/login`, {
      method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    if (!r.ok) return null;
    const res = await r.json();
    storeLogin(res.token, res.role, res.name, !!res.demo);
    resetMe();
    return homeFor(res.role);
  } catch {
    return null;
  }
}
export default function CompletePage() {
  const [token, setToken] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [mrn, setMrn] = useState('');
  const [expired, setExpired] = useState(false);
  const [home, setHome] = useState<string | null>(null);

  useEffect(() => { setToken(readToken()); }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError('');
    if (password.length < MIN_PASSWORD_LEN) {
      setError(`Use at least ${MIN_PASSWORD_LEN} characters.`);
      return;
    }
    if (new TextEncoder().encode(password).length > 72) {
      setError('Use at most 72 characters.');
      return;
    }
    if (password !== confirm) {
      setError('The passwords do not match.');
      return;
    }
    setLoading(true);
    const { status, body } = await onboardingCall('/complete', {
      method: 'POST', body: JSON.stringify({ token, password }),
    });
    setLoading(false);
    if (status === 200 && body.mrn) {
      clearToken();
      setHome(body.username ? await signIn(body.username, password) : null);
      setMrn(body.mrn);
    } else if (status === 400) {
      clearToken();
      setExpired(true);
    } else if (status === 409) {
      setError(body.message || 'No demo patient record is free right now.');
    } else if (status === 422) {
      setError(`Choose a password of ${MIN_PASSWORD_LEN} to 72 characters.`);
    } else {
      setError('Sign-up is unavailable right now. Try again later.');
    }
  }

  if (token === null) return <SignupShell title="Finish sign-up"><p>Loading...</p></SignupShell>;

  if (mrn) {
    return (
      <SignupShell title="You are signed up">
        <p role="status" style={{ color: 'var(--tx2)', marginBottom: 12 }}>
          Your account is linked to the synthetic patient record:
        </p>
        <div style={{ fontSize: 22, fontWeight: 700, textAlign: 'center', marginBottom: 12 }} data-testid="linked-mrn">
          MRN {mrn}
        </div>
        <p style={{ color: 'var(--tx3)', fontSize: 13, marginBottom: 16 }}>
          {home
            ? 'You are signed in. Next time, sign in with your email address and the password you just set.'
            : 'Sign in with your email address and the password you just set.'}
        </p>
        {home ? (
          <a href={home || PATIENT_HOME_PATH} className="btn btn-primary" style={{ display: 'block', textAlign: 'center' }}>
            Open my patient portal
          </a>
        ) : (
          <a href={PORTAL_LOGIN_PATH} className="btn btn-primary" style={{ display: 'block', textAlign: 'center' }}>
            Go to patient portal login
          </a>
        )}
      </SignupShell>
    );
  }

  if (!token || expired) {
    return (
      <SignupShell title="Finish sign-up">
        <p role="alert" style={{ color: 'var(--red)', marginBottom: 16 }}>
          This sign-up link is invalid or has expired. Start again to get a new one.
        </p>
        <a href="/signup" className="btn btn-secondary" style={{ display: 'block', textAlign: 'center' }}>
          Start again
        </a>
      </SignupShell>
    );
  }

  return (
    <SignupShell title="Set your password">
      <form onSubmit={submit} aria-label="Set password" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <label htmlFor="signup-password" style={{ fontSize: 13, color: 'var(--tx2)' }}>
          Password (at least {MIN_PASSWORD_LEN} characters)
        </label>
        <input id="signup-password" type="password" autoComplete="new-password" required
               value={password} onChange={e => setPassword(e.target.value)} />
        <label htmlFor="signup-confirm" style={{ fontSize: 13, color: 'var(--tx2)' }}>Confirm password</label>
        <input id="signup-confirm" type="password" autoComplete="new-password" required
               value={confirm} onChange={e => setConfirm(e.target.value)} />
        {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
        <button type="submit" className="btn btn-primary" disabled={loading}>
          {loading ? 'Finishing...' : 'Finish sign-up'}
        </button>
      </form>
    </SignupShell>
  );
}
