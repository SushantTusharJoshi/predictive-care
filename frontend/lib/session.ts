import { api } from './api';
import type { Me } from './roles';

// One GET /auth/me per page load, shared by the nav and the role gate.
let pending: Promise<Me> | null = null;

export function loadMe(): Promise<Me> {
  if (!pending) {
    pending = api('/auth/me').catch(err => {
      pending = null;
      throw err;
    });
  }
  return pending;
}

export function resetMe() {
  pending = null;
}
