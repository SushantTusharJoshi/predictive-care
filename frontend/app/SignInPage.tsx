'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, login as doLogin } from '../lib/api';
import { DEMO_ACCOUNTS, homeFor, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';
import { AuthShell } from '../components/AuthShell';
import { Alert, Button, ErrorSummary, errorFor, Field, Input, type FormError } from '../components/ui';

const USERNAME = 'login-username';
const PASSWORD = 'login-password';

// The sign-in form and the demo logins; app/page.tsx renders it and names the tab.
export function SignInPage() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [demoError, setDemoError] = useState('');
  const [loading, setLoading] = useState(false);
  const router = useRouter();

  function fail(next: FormError[]) {
    setErrors(next);
    setAttempt(a => a + 1);
  }

  async function handleLogin(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setDemoError('');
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
      signedIn(res);
    } catch (err: any) {
      fail([{ field: USERNAME, message: 'Invalid credentials. Check your username and password and try again.' }]);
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

  async function quickLogin(u: string) {
    setUsername(u); setPassword(u); setErrors([]); setDemoError('');
    try {
      const res = await api('/auth/login', { method: 'POST', body: JSON.stringify({ username: u, password: u }) });
      signedIn(res);
    } catch { setDemoError('Demo sign-in failed. Try again, or sign in with the form above.'); }
  }

  const showDemoLogins = process.env.NEXT_PUBLIC_DEMO_LOGINS !== 'false';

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
        {demoError && <Alert tone="danger">{demoError}</Alert>}
        {DEMO_ACCOUNTS.map(group => (
          <div key={group.role} role="group" aria-label={`${roleLabel(group.role)} demo logins`}
            className="ui-login__demo-group">
            <span className="ui-login__demo-role">{roleLabel(group.role)}</span>
            <div className="ui-cluster">
              {group.users.map(u => (
                <Button key={u} variant="secondary" onClick={() => quickLogin(u)}>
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
