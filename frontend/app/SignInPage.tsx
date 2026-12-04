'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, ApiError, login as doLogin } from '../lib/api';
import { DEMO_ACCOUNTS, homeFor, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';
import { saveChallenge } from '../lib/mfa';
import { AuthShell } from '../components/AuthShell';
import { Button, Checkbox, ErrorSummary, errorFor, Field, Icon, Input, type FormError } from '../components/ui';

const USERNAME = 'login-username';
const PASSWORD = 'login-password';
const DEMO_EMAIL = 'demo-email';
const DEMO_CONSENT = 'demo-consent';

// The same wording the backend keeps with each lead (CONSENT_TEXT in backend/app/routers/demo_leads.py)
export const DEMO_CONSENT_TEXT = 'Send me follow-up about PredictiveCare. I can ask for deletion anytime.';
export const DEMO_PRIVACY_TEXT = 'We only use this email to follow up about PredictiveCare and delete it after 90 days.';
const DEMO_FAILED = 'Demo sign-in failed. Try again, or sign in with the form above.';

// What the demo buttons need before they sign in; the server checks the same (POST /auth/demo-login)
function demoProblems(email: string, consent: boolean): FormError[] {
  const problems: FormError[] = [];
  if (!email.trim()) problems.push({ field: DEMO_EMAIL, message: 'Enter your email address to use a demo account.' });
  else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
    problems.push({ field: DEMO_EMAIL, message: 'Enter a valid email address, like name@example.com.' });
  }
  if (!consent) problems.push({ field: DEMO_CONSENT, message: 'Tick the box to agree to follow-up about PredictiveCare.' });
  return problems;
}

// A refused demo sign-in, as the error summary shows it: the field the server named, else the whole form
function demoServerError(err: unknown): FormError {
  if (err instanceof ApiError && err.status === 429) {
    return { message: 'Too many demo sign-ins. Wait a few minutes, then try again.' };
  }
  if (err instanceof ApiError && err.status === 400) {
    try {
      const body = JSON.parse(err.message);
      const field = body.field === 'consent' ? DEMO_CONSENT : body.field === 'email' ? DEMO_EMAIL : undefined;
      if (typeof body.detail === 'string') return { field, message: body.detail };
    } catch { /* not JSON: the generic message below */ }
  }
  return { message: DEMO_FAILED };
}

// The sign-in form and the demo logins; app/page.tsx renders it and names the tab.
export function SignInPage() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [demoEmail, setDemoEmail] = useState('');
  const [demoConsent, setDemoConsent] = useState(false);
  const [demoErrors, setDemoErrors] = useState<FormError[]>([]);
  const [demoAttempt, setDemoAttempt] = useState(0);
  const [demoBusy, setDemoBusy] = useState('');
  const [loading, setLoading] = useState(false);
  const router = useRouter();

  function fail(next: FormError[]) {
    setErrors(next);
    setAttempt(a => a + 1);
  }

  function demoFail(next: FormError[]) {
    setDemoErrors(next);
    setDemoAttempt(a => a + 1);
  }

  async function handleLogin(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setDemoErrors([]);
    const missing: FormError[] = [];
    if (!username.trim()) missing.push({ field: USERNAME, message: 'Enter your username.' });
    if (!password) missing.push({ field: PASSWORD, message: 'Enter your password.' });
    if (missing.length) { fail(missing); return; }
    setLoading(true);
    setErrors([]);
    try {
      const res = await api('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      // a staff account with two-factor on: the code step next, no session yet
      if (res.mfa_required) {
        saveChallenge(res.mfa_token);
        router.push('/sign-in/code');
        return;
      }
      signedIn(res);
      // a real staff account without two-factor sign-in (first sign-in, or after an admin reset): set it up first
      if (res.mfa_enrolment_required) router.push('/account/two-factor');
    } catch (err: any) {
      // 403: a demo account name, which signs in through the demo section below
      fail([{ field: USERNAME, message: err instanceof ApiError && err.status === 403
        ? 'Demo accounts sign in with the demo section below: enter your email there, then choose the account.'
        : 'Invalid credentials. Check your username and password and try again.' }]);
    } finally {
      setLoading(false);
    }
  }

  // Each role lands on its own home; the nav and the screens are rebuilt from GET /auth/me.
  function signedIn(res: any) {
    doLogin(res.token, res.role, res.name, !!res.demo);
    resetMe();
    router.push(homeFor(res.role));
  }

  // A demo button: the email and consent above it first, then POST /auth/demo-login. What was typed stays.
  async function quickLogin(u: string) {
    setErrors([]);
    const problems = demoProblems(demoEmail, demoConsent);
    if (problems.length) { demoFail(problems); return; }
    setDemoErrors([]);
    setDemoBusy(u);
    try {
      const res = await api('/auth/demo-login', {
        method: 'POST',
        body: JSON.stringify({ username: u, email: demoEmail.trim(), consent: demoConsent }),
      });
      signedIn(res);
    } catch (err) {
      demoFail([demoServerError(err)]);
    } finally {
      setDemoBusy('');
    }
  }

  const showDemoLogins = process.env.NEXT_PUBLIC_DEMO_LOGINS !== 'false';
  const consentError = errorFor(demoErrors, DEMO_CONSENT);

  return (
    <AuthShell title="Sign in" lead="Intelligent patient health forecasting"
      note="HIPAA-Compliant · XGBoost/LightGBM · SHAP Explainability"
      links={<>
        <a href="/signup">New patient? Sign up</a>
        <a href="/reset-password">Forgot your password?</a>
      </>}>
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={handleLogin} aria-label="Sign in" noValidate>
        <Field label="Username" error={errorFor(errors, USERNAME)}>
          <Input id={USERNAME} name="username" autoComplete="username" aria-required="true"
            value={username} onChange={e => setUsername(e.target.value)} />
        </Field>
        <Field label="Password" error={errorFor(errors, PASSWORD)}>
          <Input id={PASSWORD} name="password" autoComplete="current-password" aria-required="true"
            type="password" value={password} onChange={e => setPassword(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" fullWidth loading={loading} loadingText="Signing in...">
          Sign In
        </Button>
      </form>

      {showDemoLogins && <section aria-labelledby="demo-title" className="ui-login__demo">
        <h2 id="demo-title" className="ui-login__demo-title">Demo accounts: one-click sign-in</h2>
        {demoErrors.length > 0 && <ErrorSummary errors={demoErrors} focusKey={demoAttempt} />}
        <div className="ui-login__demo-gate">
          <Field label="Email address" hint={DEMO_PRIVACY_TEXT} error={errorFor(demoErrors, DEMO_EMAIL)}>
            <Input id={DEMO_EMAIL} name="demo-email" type="email" autoComplete="email" aria-required="true"
              spellCheck={false} value={demoEmail} onChange={e => setDemoEmail(e.target.value)} />
          </Field>
          <div className="ui-field">
            <Checkbox id={DEMO_CONSENT} name="demo-consent" label={DEMO_CONSENT_TEXT} aria-required="true"
              checked={demoConsent} onChange={e => setDemoConsent(e.target.checked)}
              aria-invalid={consentError ? true : undefined}
              aria-describedby={consentError ? `${DEMO_CONSENT}-error` : undefined} />
            {consentError && (
              <p id={`${DEMO_CONSENT}-error`} className="ui-field__error">
                <Icon name="alert-octagon" size={18} />
                <span>{consentError}</span>
              </p>
            )}
          </div>
        </div>
        {DEMO_ACCOUNTS.map(group => (
          <div key={group.role} role="group" aria-label={`${roleLabel(group.role)} demo logins`}
            className="ui-login__demo-group">
            <span className="ui-login__demo-role">{roleLabel(group.role)}</span>
            <div className="ui-cluster">
              {group.users.map(u => (
                <Button key={u} variant="secondary" loading={demoBusy === u} onClick={() => quickLogin(u)}>
                  {u}
                </Button>
              ))}
            </div>
          </div>
        ))}
      </section>}
    </AuthShell>
  );
}
