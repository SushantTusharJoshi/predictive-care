'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, login as doLogin } from '../lib/api';
import { DEMO_ACCOUNTS, homeFor, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';
import { Alert, Button, Card, Field, Input, ThemeToggle } from '../components/ui';

export default function LoginPage() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const router = useRouter();

  async function handleLogin(e?: React.FormEvent) {
    if (e) e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await api('/auth/login', {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      });
      signedIn(res);
    } catch (err: any) {
      setError('Invalid credentials');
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
    setUsername(u); setPassword(u); setError('');
    try {
      const res = await api('/auth/login', { method: 'POST', body: JSON.stringify({ username: u, password: u }) });
      signedIn(res);
    } catch { setError('Failed'); }
  }

  const showDemoLogins = process.env.NEXT_PUBLIC_DEMO_LOGINS !== 'false';

  return (
    <main id="main" className="ui-auth">
      <div className="ui-auth__top"><ThemeToggle /></div>
      <Card as="div" padding="lg" className="ui-auth__card">
        <div className="ui-login__brand">
          <span className="ui-brand-accent">Predictive</span>Care
        </div>
        <p className="ui-login__tagline">Intelligent Patient Health Forecasting</p>
        <p className="ui-login__meta">HIPAA-Compliant · XGBoost/LightGBM · SHAP Explainability</p>

        <form onSubmit={handleLogin} aria-label="Sign in" className="ui-login__form">
          <Field label="Username">
            <Input id="login-username" name="username" autoComplete="username"
              value={username} onChange={e => setUsername(e.target.value)} />
          </Field>
          <Field label="Password">
            <Input id="login-password" name="password" autoComplete="current-password"
              type="password" value={password} onChange={e => setPassword(e.target.value)} />
          </Field>
          {error && <Alert tone="danger">{error}</Alert>}
          <Button type="submit" variant="primary" fullWidth loading={loading} loadingText="Signing in...">
            Sign In
          </Button>
        </form>

        <p className="ui-login__signup">
          <a href="/signup">New patient? Sign up</a>
        </p>

        {showDemoLogins && <div className="ui-login__demo">
          <p className="ui-login__demo-title">Quick Login (Demo)</p>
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
        </div>}
      </Card>
    </main>
  );
}
