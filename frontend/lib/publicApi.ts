import { apiBase } from './api';

// Unauthenticated JSON POST for the reset and unsubscribe pages: returns the status and the parsed body
// instead of throwing, so a page can tell a weak password (422) from a used link (400).
export async function postPublic(path: string, body: unknown): Promise<{ status: number; data: any }> {
  const r = await fetch(`${apiBase()}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    cache: 'no-store',
  });
  let data: any = null;
  try { data = await r.json(); } catch { data = null; }
  return { status: r.status, data };
}
