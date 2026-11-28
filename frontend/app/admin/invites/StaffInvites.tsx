'use client';
import { useEffect, useState } from 'react';
import { api, ApiError } from '../../../lib/api';

export const INVITE_ROLES = ['physician', 'nurse', 'pharmacist', 'coordinator'] as const;

export type Invite = {
  id: string;
  email_masked: string;
  role: string;
  status: 'pending' | 'accepted' | 'expired' | 'revoked';
  care_team_mrns: string[];
  same_team_as: string | null;
  invited_by: string;
  created_at: string;
  expires_at: string;
};

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    try { return JSON.parse(err.message).message || fallback; } catch { return fallback; }
  }
  return fallback;
}

// Admin: invite a physician, nurse, pharmacist or coordinator by email. Patients are referred to by MRN only
// (the admin view is de-identified). With EMAIL_PROVIDER=console the API returns the link, shown here to copy.
export function StaffInvites() {
  const [invites, setInvites] = useState<Invite[]>([]);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<string>('nurse');
  const [mrns, setMrns] = useState('');
  const [sameTeam, setSameTeam] = useState('');
  const [message, setMessage] = useState('');
  const [link, setLink] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function load() {
    try {
      const res = await api('/staff/invites');
      setInvites(res.invites || []);
    } catch (err) {
      setError(errorMessage(err, 'Invitations could not be loaded.'));
    }
  }

  useEffect(() => { load(); }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(''); setMessage(''); setLink('');
    setBusy(true);
    try {
      const res = await api('/staff/invites', {
        method: 'POST',
        body: JSON.stringify({
          email: email.trim(), role,
          care_team_mrns: mrns.split(/[\s,]+/).map(m => m.trim()).filter(Boolean),
          same_team_as: sameTeam.trim() || null,
        }),
      });
      setMessage(res.message || 'Invitation sent.');
      if (res.invite_link) setLink(res.invite_link);
      setEmail(''); setMrns(''); setSameTeam('');
      await load();
    } catch (err) {
      setError(errorMessage(err, 'The invitation could not be created.'));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(id: string) {
    setError('');
    try {
      await api(`/staff/invites/${id}/revoke`, { method: 'POST' });
      await load();
    } catch (err) {
      setError(errorMessage(err, 'The invitation could not be revoked.'));
    }
  }

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      <form onSubmit={submit} aria-label="Invite staff" className="card" style={{ display: 'grid', gap: 10, maxWidth: 560 }}>
        <label htmlFor="invite-email" style={{ fontSize: 13, color: 'var(--tx2)' }}>Email address</label>
        <input id="invite-email" type="email" required value={email} onChange={e => setEmail(e.target.value)} />
        <label htmlFor="invite-role" style={{ fontSize: 13, color: 'var(--tx2)' }}>Role</label>
        <select id="invite-role" value={role} onChange={e => setRole(e.target.value)}>
          {INVITE_ROLES.map(r => <option key={r} value={r}>{r}</option>)}
        </select>
        <label htmlFor="invite-mrns" style={{ fontSize: 13, color: 'var(--tx2)' }}>
          Care-team patients by MRN (optional, comma or space separated)
        </label>
        <input id="invite-mrns" value={mrns} onChange={e => setMrns(e.target.value)} placeholder="PC-0000001, PC-0000002" />
        <label htmlFor="invite-same-team" style={{ fontSize: 13, color: 'var(--tx2)' }}>
          Same care team as staff username (optional)
        </label>
        <input id="invite-same-team" value={sameTeam} onChange={e => setSameTeam(e.target.value)} placeholder="dr.patel" />
        <button type="submit" className="btn btn-primary" disabled={busy}>{busy ? 'Sending...' : 'Send invitation'}</button>
        {message && <p role="status" style={{ fontSize: 13 }}>{message}</p>}
        {link && (
          <div style={{ fontSize: 13 }}>
            <p style={{ color: 'var(--tx3)' }}>Demo email mode: no email was sent. Give the invitee this link:</p>
            <code data-testid="invite-link" style={{ wordBreak: 'break-all' }}>{link}</code>
          </div>
        )}
        {error && <p role="alert" style={{ color: 'var(--red)', fontSize: 13 }}>{error}</p>}
      </form>

      <div className="card" style={{ overflowX: 'auto' }}>
        <h2 style={{ fontSize: 16, fontWeight: 600, marginBottom: 8 }}>Invitations</h2>
        {invites.length === 0 ? <p style={{ color: 'var(--tx3)', fontSize: 13 }}>No invitations yet.</p> : (
          <table aria-label="Invitations" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr><th align="left">Email</th><th align="left">Role</th><th align="left">Status</th>
                <th align="left">Care team (MRN)</th><th align="left">Expires</th><th /></tr>
            </thead>
            <tbody>
              {invites.map(inv => (
                <tr key={inv.id}>
                  <td>{inv.email_masked}</td>
                  <td>{inv.role}</td>
                  <td>{inv.status}</td>
                  <td>{[...inv.care_team_mrns, ...(inv.same_team_as ? [`same as ${inv.same_team_as}`] : [])].join(', ') || '-'}</td>
                  <td>{new Date(inv.expires_at).toLocaleString()}</td>
                  <td>
                    {inv.status === 'pending' && (
                      <button type="button" className="btn btn-secondary" onClick={() => revoke(inv.id)}
                              aria-label={`Revoke invitation for ${inv.email_masked}`}>Revoke</button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
