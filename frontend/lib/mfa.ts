// Two-factor sign-in (backend/app/routers/mfa.py). After the password step, /auth/login answers
// { mfa_required, mfa_token } for a staff account with two-factor on; the challenge waits in sessionStorage
// (this tab only, gone when it closes) until /sign-in/code trades it and a code for the session token.
const KEY = 'mfa_token';

export function saveChallenge(token: string) {
  try { sessionStorage.setItem(KEY, token); } catch { /* storage off: the code page asks to sign in again */ }
}

export function readChallenge(): string {
  try { return sessionStorage.getItem(KEY) || ''; } catch { return ''; }
}

export function clearChallenge() {
  try { sessionStorage.removeItem(KEY); } catch { /* nothing stored */ }
}

// The staff roles that use two-factor sign-in (MFA_ROLES in backend/app/services/mfa.py). Demo accounts do not.
export const MFA_ROLES = ['physician', 'nurse', 'coordinator', 'pharmacist', 'admin'];
