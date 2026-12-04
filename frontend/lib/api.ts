const API = process.env.NEXT_PUBLIC_API_BASE || 'http://localhost:8000';

export function apiBase() { return API; }

// Calls where a 401 is the answer itself (a wrong password at sign-in, a wrong code at the code step), not an expired
// session: the page shows the message, so these neither clear the stored session nor leave the page. Every other
// 401 still signs out. The enrol and disable checks on /account/two-factor answer a wrong password or code with 400,
// which never signs out, so a 401 there only means the session ended. (The code step posts with publicApi, which
// never redirects; /auth/mfa/verify is listed so any caller of api() gets the same.)
export const ANSWERED_401 = new Set(['/auth/login', '/auth/mfa/verify']);

export async function api(path: string, opts?: RequestInit) {
  const token = typeof window !== 'undefined' ? localStorage.getItem('token') : null;
  const headers: Record<string, string> = { 'Content-Type': 'application/json', ...opts?.headers as Record<string, string> };
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const r = await fetch(`${API}${path}`, { ...opts, headers, cache: 'no-store' });
  if (r.status === 401 && ANSWERED_401.has(path.split('?')[0])) throw new ApiError(401, await r.text());
  if (r.status === 401) {
    if (typeof window !== 'undefined') {
      localStorage.clear();
      window.location.href = '/';
    }
    throw new Error('Unauthorized');
  }
  if (!r.ok) {
    const text = await r.text();
    if (r.status === 403 && needsTwoFactorSetup(text) && typeof window !== 'undefined'
        && window.location.pathname !== TWO_FACTOR_PAGE) {
      window.location.href = TWO_FACTOR_PAGE;
    }
    throw new ApiError(r.status, text);
  }
  return r.json();
}

// A real staff account must set up two-factor sign-in before any staff route answers (NFR-4.3.2): the server says so
// with this 403 (MFA_SETUP_REQUIRED in backend/app/services/auth.py), and any page then goes to the setup page.
export const MFA_SETUP_REQUIRED = 'Set up two-factor sign-in before using staff pages.';
export const TWO_FACTOR_PAGE = '/account/two-factor';

export function needsTwoFactorSetup(body: string): boolean {
  try { return JSON.parse(body)?.detail === MFA_SETUP_REQUIRED; } catch { return false; }
}

// A refused or failed call. The server is the source of truth for access: screens check status 403
// and show a "not available for your role" message instead of an error.
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export function isForbidden(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403;
}

export function getToken() { return typeof window !== 'undefined' ? localStorage.getItem('token') : null; }
export function getRole() { return typeof window !== 'undefined' ? localStorage.getItem('role') || '' : ''; }
export function getName() { return typeof window !== 'undefined' ? localStorage.getItem('name') || '' : ''; }

export function getDemo() { return typeof window !== 'undefined' && localStorage.getItem('demo') === 'true'; }

export function login(token: string, role: string, name: string, demo = false) {
  localStorage.setItem('token', token);
  localStorage.setItem('role', role);
  localStorage.setItem('name', name);
  localStorage.setItem('demo', String(demo));
}

export function logout() {
  localStorage.clear();
  window.location.href = '/';
}
