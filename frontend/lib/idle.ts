// Idle sign-out (rule 41). After IDLE_LIMIT_MS with no keyboard, pointer, touch or scroll input in any tab, the
// session ends the same way a 401 does (local sign-in data cleared, back to sign-in). WARN_BEFORE_MS earlier a
// warning offers "Stay signed in". 30 minutes matches the backend's SESSION_TIMEOUT_MINUTES default.
// The last activity time is shared through localStorage, so working in one tab keeps the others signed in.
export const IDLE_LIMIT_MS = 30 * 60 * 1000;
export const WARN_BEFORE_MS = 2 * 60 * 1000;
export const LAST_ACTIVITY_KEY = 'lastActivity';

export type IdlePhase = 'active' | 'warning' | 'expired';

export function idlePhase(now: number, lastActivity: number, limit = IDLE_LIMIT_MS, warnBefore = WARN_BEFORE_MS): IdlePhase {
  const idle = now - lastActivity;
  if (idle >= limit) return 'expired';
  if (idle >= limit - warnBefore) return 'warning';
  return 'active';
}

export function secondsLeft(now: number, lastActivity: number, limit = IDLE_LIMIT_MS): number {
  return Math.max(0, Math.ceil((lastActivity + limit - now) / 1000));
}

export function readLastActivity(fallback: number): number {
  try {
    const v = Number(localStorage.getItem(LAST_ACTIVITY_KEY));
    return Number.isFinite(v) && v > 0 ? v : fallback;
  } catch { return fallback; }
}

export function markActivity(now: number): void {
  try { localStorage.setItem(LAST_ACTIVITY_KEY, String(now)); } catch {}
}

export function signOutForIdle(): void {
  try { localStorage.clear(); } catch {}
  window.location.href = '/';
}
