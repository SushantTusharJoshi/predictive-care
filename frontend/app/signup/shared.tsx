// Shared pieces of the email sign-up pages (/signup, /signup/verify, /signup/complete).
import { apiBase } from '../../lib/api';

// The verified token travels from /signup/verify to /signup/complete in sessionStorage, not the URL.
export const TOKEN_KEY = 'signup_token';
// The main login page; a sign-up account uses its email as the username.
export const PORTAL_LOGIN_PATH = '/';
// The portal's patient home (reads GET /patients/me); a patient lands here after sign-up.
export const PATIENT_HOME_PATH = '/portal/patient';
export const MIN_PASSWORD_LEN = 10;

export type ApiResult = { status: number; body: Record<string, any> };

// Plain fetch, not lib/api's api(): these pages have no session, and a 4xx here is an answer to show.
export async function onboardingCall(path: string, init?: RequestInit): Promise<ApiResult> {
  try {
    const r = await fetch(`${apiBase()}/onboarding${path}`, {
      ...init, cache: 'no-store', headers: { 'Content-Type': 'application/json' },
    });
    let body: Record<string, any> = {};
    try { body = await r.json(); } catch { body = {}; }
    return { status: r.status, body };
  } catch {
    return { status: 0, body: {} };
  }
}

export function readToken(): string {
  try { return sessionStorage.getItem(TOKEN_KEY) || ''; } catch { return ''; }
}

export function saveToken(token: string) {
  try { sessionStorage.setItem(TOKEN_KEY, token); } catch { /* private mode: complete page asks to start again */ }
}

export function clearToken() {
  try { sessionStorage.removeItem(TOKEN_KEY); } catch { /* nothing stored */ }
}

export function SignupShell({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
      <div className="card" style={{ width: '100%', maxWidth: 420 }}>
        <div style={{ fontSize: 24, fontWeight: 700, marginBottom: 4, textAlign: 'center' }}>
          <span style={{ color: 'var(--accent)' }}>Predictive</span>Care
        </div>
        <h1 style={{ fontSize: 18, fontWeight: 600, margin: '12px 0 16px', textAlign: 'center' }}>{title}</h1>
        {children}
        <p style={{ fontSize: 12, color: 'var(--tx3)', marginTop: 20, lineHeight: 1.5 }}>
          Demo only: every patient record in PredictiveCare is synthetic, and nothing here is medical advice.
        </p>
        <p style={{ fontSize: 13, marginTop: 8, textAlign: 'center' }}>
          <a href={PORTAL_LOGIN_PATH} style={{ color: 'var(--accent)' }}>Already have an account? Sign in</a>
        </p>
      </div>
    </main>
  );
}
