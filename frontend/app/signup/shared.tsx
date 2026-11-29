// Shared pieces of the email sign-up pages (/signup, /signup/verify, /signup/complete).
import { apiBase } from '../../lib/api';
import { AuthShell } from '../../components/AuthShell';

// The verified token travels from /signup/verify to /signup/complete in sessionStorage, not the URL.
export const TOKEN_KEY = 'signup_token';
// The main login page; a sign-up account uses its email as the username.
export const PORTAL_LOGIN_PATH = '/';
// The portal's patient home (reads GET /patients/me); a patient lands here after sign-up.
export const PATIENT_HOME_PATH = '/portal/patient';
export const MIN_PASSWORD_LEN = 12;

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

// The frame of the three sign-up pages: the shared sign-in frame with the demo note and a way back to sign in.
export function SignupShell({ title, lead, children }: { title: string; lead?: React.ReactNode; children: React.ReactNode }) {
  return (
    <AuthShell title={title} lead={lead}
      note="Demo only: every patient record in PredictiveCare is synthetic, and nothing here is medical advice."
      links={<a href={PORTAL_LOGIN_PATH}>Already have an account? Sign in</a>}>
      {children}
    </AuthShell>
  );
}
