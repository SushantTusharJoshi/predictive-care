'use client';
import { useEffect, useRef, useState } from 'react';
import { api, ApiError, isForbidden } from '../../../lib/api';
import {
  Alert, Badge, Button, Card, DataTable, Field, Input, Select, Skeleton, Stack, type Column, type Tone,
} from '../../../components/ui';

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
  // L-9: copied-team patients waiting for, or decided by, a physician on that team (accepted invites only)
  team_confirmation?: { pending: number; confirmed: number; declined: number } | null;
};

const STATUS_TONE: Record<Invite['status'], Tone> = { pending: 'info', accepted: 'success', expired: 'neutral', revoked: 'neutral' };

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    try { return JSON.parse(err.message).message || fallback; } catch { return fallback; }
  }
  return fallback;
}

function teamText(inv: Invite): string {
  const c = inv.team_confirmation;
  if (!inv.same_team_as || !c) return '';
  return [c.pending && `${c.pending} waiting for a physician`, c.confirmed && `${c.confirmed} confirmed`,
    c.declined && `${c.declined} declined`].filter(Boolean).join(', ');
}

// Admin: invite a physician, nurse, pharmacist or coordinator by email. Patients are referred to by MRN only
// (the admin view is de-identified). With EMAIL_PROVIDER=console the API returns the link, shown here to copy.
// The demo admin may look at the list but not send or revoke (the API answers 403), so those controls are left
// out for it, with a note that says why.
export function StaffInvites() {
  const [invites, setInvites] = useState<Invite[] | null>(null);
  const [canSend, setCanSend] = useState(true);
  const [email, setEmail] = useState('');
  const [role, setRole] = useState<string>('nurse');
  const [mrns, setMrns] = useState('');
  const [sameTeam, setSameTeam] = useState('');
  const [message, setMessage] = useState('');
  const [link, setLink] = useState('');
  const [error, setError] = useState('');
  // what the viewer must fix before anything is sent (rule 15: summary at the top, linked to the field)
  const [emailError, setEmailError] = useState('');
  const [loadError, setLoadError] = useState('');
  const [busy, setBusy] = useState(false);
  const errorRef = useRef<HTMLDivElement>(null);

  async function load() {
    try {
      const res = await api('/staff/invites');
      setInvites(res.invites || []);
      setCanSend(res.can_send !== false);
      setLoadError('');
    } catch (err) {
      setLoadError(errorMessage(err, 'Invitations could not be loaded.'));
    }
  }

  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!error && !emailError) return;
    errorRef.current?.focus();
    // the page title says so too, for screen reader users who move by title (rule 15)
    const title = document.title;
    if (!title.startsWith('Error:')) document.title = `Error: ${title}`;
    return () => { document.title = title; };
  }, [error, emailError]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(''); setMessage(''); setLink('');
    const address = email.trim();
    const problem = !address ? 'Enter the email address of the person to invite.'
      : !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(address) ? 'Enter an email address like name@clinic.example.' : '';
    setEmailError(problem);
    if (problem) return;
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
      if (isForbidden(err)) setCanSend(false);
      else setError(errorMessage(err, 'The invitation could not be created.'));
    } finally {
      setBusy(false);
    }
  }

  async function revoke(inv: Invite) {
    setError(''); setMessage(''); setLink('');
    try {
      await api(`/staff/invites/${inv.id}/revoke`, { method: 'POST' });
      setMessage(`Invitation for ${inv.email_masked} revoked.`);
      await load();
    } catch (err) {
      if (isForbidden(err)) setCanSend(false);
      else setError(errorMessage(err, 'The invitation could not be revoked.'));
    }
  }

  const columns: Column<Invite>[] = [
    { key: 'email_masked', header: 'Email', minWidth: 180, rowHeader: true },
    { key: 'role', header: 'Role', render: inv => <span className="ui-capitalize">{inv.role}</span> },
    { key: 'status', header: 'Status',
      render: inv => <Badge tone={STATUS_TONE[inv.status] ?? 'neutral'}><span className="ui-capitalize">{inv.status}</span></Badge> },
    { key: 'team', header: 'Care team (MRN)', minWidth: 200,
      render: inv => {
        const listed = [...inv.care_team_mrns, ...(inv.same_team_as ? [`same as ${inv.same_team_as}`] : [])].join(', ') || '-';
        const team = teamText(inv);
        return (<>{listed}{team && <div className="ui-text-muted ui-text-sm">{team}</div>}</>);
      } },
    { key: 'expires', header: 'Expires', numeric: true, minWidth: 160,
      render: inv => new Date(inv.expires_at).toLocaleString() },
    ...(canSend ? [{
      key: 'actions', header: <span className="sr-only">Actions</span>,
      render: (inv: Invite) => inv.status === 'pending' && (
        <Button icon="x" onClick={() => revoke(inv)} aria-label={`Revoke invitation for ${inv.email_masked}`}>Revoke</Button>
      ),
    }] : []),
  ];

  return (
    <Stack gap={6}>
      {!canSend && (
        <Alert tone="info" role={null} title="Sending invites is turned off for demo accounts">
          You can see the invitations below. A configured administrator account sends and revokes them.
        </Alert>
      )}
      {message && <Alert tone="success" title={message} />}
      {(error || emailError) && (
        <div ref={errorRef} tabIndex={-1}>
          {emailError ? (
            <Alert tone="danger" title="Error: the invitation was not sent">
              <a href="#invite-email">{emailError}</a>
            </Alert>
          ) : (
            <Alert tone="danger" title="Error: nothing was changed">{error}</Alert>
          )}
        </div>
      )}

      {canSend && (
        <Card title="Invite a staff member">
          <form onSubmit={submit} aria-label="Invite staff" className="ui-stack" noValidate>
            <Field label="Email address" error={emailError || undefined}>
              <Input id="invite-email" type="email" aria-required autoComplete="off" value={email}
                onChange={e => setEmail(e.target.value)} />
            </Field>
            <Field label="Role">
              <Select value={role} onChange={e => setRole(e.target.value)}>
                {INVITE_ROLES.map(r => <option key={r} value={r}>{r}</option>)}
              </Select>
            </Field>
            <Field label="Care-team patients by MRN" optional hint="Comma or space separated, for example PC-0000001, PC-0000002.">
              <Input value={mrns} onChange={e => setMrns(e.target.value)} />
            </Field>
            <Field label="Same care team as staff username" optional
              hint="For example dr.patel. A physician on that team confirms before the new staff member sees those patients.">
              <Input value={sameTeam} onChange={e => setSameTeam(e.target.value)} />
            </Field>
            <div>
              <Button type="submit" variant="primary" icon="mail" loading={busy} loadingText="Sending...">Send invitation</Button>
            </div>
            {link && (
              <div className="ui-stack">
                <p className="ui-text-secondary">Demo email mode: no email was sent. Give the invitee this link:</p>
                <code data-testid="invite-link" className="break-all">{link}</code>
              </div>
            )}
          </form>
        </Card>
      )}

      <Card title="Sent invitations" description="Emails are masked. Patients appear by MRN only.">
        {loadError && !invites ? (
          <Alert tone="danger" title="Could not load the invitations" action={<Button icon="refresh" onClick={load}>Try again</Button>}>
            {loadError}
          </Alert>
        ) : !invites ? (
          <Skeleton label="Loading invitations..." lines={3} height={44} />
        ) : (
          <DataTable caption="Invitations" captionHidden columns={columns} rows={invites} rowKey={inv => inv.id}
            maxHeight={null} emptyTitle="No invitations yet."
            emptyDescription={canSend ? 'Invitations you send appear here with their status.' : undefined} />
        )}
      </Card>
    </Stack>
  );
}
