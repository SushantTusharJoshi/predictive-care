'use client';
import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, login as doLogin } from '../lib/api';
import { DEMO_ACCOUNTS, homeFor, roleLabel } from '../lib/roles';
import { resetMe } from '../lib/session';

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
    <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <div className="card" style={{ width: 440, maxWidth: '100%', textAlign: 'center' }}>
        <div style={{ fontSize: 28, fontWeight: 700, marginBottom: 4 }}>
          <span style={{ color: 'var(--accent)' }}>Predictive</span>Care
        </div>
        <div style={{ color: 'var(--tx3)', fontSize: 14, marginBottom: 4 }}>
          Intelligent Patient Health Forecasting
        </div>
        <div style={{ color: 'var(--accent2)', fontSize: 11, marginBottom: 24, fontWeight: 600 }}>
          HIPAA-Compliant · XGBoost/LightGBM · SHAP Explainability
        </div>

        <form onSubmit={handleLogin} aria-label="Sign in"
              style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <label htmlFor="login-username" className="sr-only">Username</label>
          <input id="login-username" name="username" autoComplete="username" placeholder="Username"
                 value={username} onChange={e => setUsername(e.target.value)} />
          <label htmlFor="login-password" className="sr-only">Password</label>
          <input id="login-password" name="password" autoComplete="current-password" placeholder="Password"
                 type="password" value={password} onChange={e => setPassword(e.target.value)} />
          {error && <div role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</div>}
          <button type="submit" className="btn btn-primary" disabled={loading}>
            {loading ? 'Signing in...' : 'Sign In'}
          </button>
        </form>

        <p style={{ marginTop: 12, fontSize: 13, color: 'var(--tx2)' }}>
          New patient? <a href="/signup">Sign up with your email</a>
        </p>

        {showDemoLogins && <div style={{ marginTop: 20, borderTop: '1px solid var(--border)', paddingTop: 16 }}>
          <div style={{ fontSize: 12, color: 'var(--tx3)', marginBottom: 8 }}>Quick Login (Demo)</div>
          {DEMO_ACCOUNTS.map(group => (
            <div key={group.role} role="group" aria-label={`${roleLabel(group.role)} demo logins`}
              style={{ display: 'flex', gap: 8, alignItems: 'center', justifyContent: 'center', flexWrap: 'wrap', marginBottom: 6 }}>
              <span style={{ fontSize: 12, color: 'var(--tx3)', minWidth: 110, textAlign: 'right' }}>{roleLabel(group.role)}</span>
              {group.users.map(u => (
                <button key={u} type="button" className="btn btn-secondary" style={{ fontSize: 12, padding: '4px 12px' }}
                  onClick={() => quickLogin(u)}>
                  {u}
                </button>
              ))}
            </div>
          ))}
        </div>}
      </div>
    </div>
  );
}
