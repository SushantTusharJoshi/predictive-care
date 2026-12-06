'use client';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { ApiError, api } from '../../lib/api';
import { formatDate } from '../clinical/format';
import {
  Alert, Badge, Button, Card, Cluster, ConfirmDialog, EmptyState, ErrorSummary, Field, Input, Skeleton, Stack, errorFor,
  type FormError, type Tone,
} from '../ui';

// FR-3.3.5 on the patient's home: who may see my reminders. GET /patients/me/caregivers lists the patient's own
// links; the patient invites by email (POST) and removes access (POST .../revoke). A caregiver sees only upcoming
// reminders, how often doses were taken, and approved visits; never anything else on the record. A link the caregiver
// ended itself (revoked_by "caregiver") says so, with the date, instead of reading like one the patient removed.
export type CaregiverLink = {
  id: string; email: string; status: 'pending' | 'active' | 'expired' | 'revoked';
  created_at: string; expires_at: string; accepted_at: string | null; revoked_at: string | null;
  revoked_by?: 'patient' | 'admin' | 'caregiver' | null;
};

const EMAIL = 'caregiver-email';

const STATUS: Record<CaregiverLink['status'], { text: string; tone: Tone; icon: boolean | 'clock' }> = {
  pending: { text: 'Invitation sent', tone: 'neutral', icon: 'clock' },
  active: { text: 'Can see your reminders', tone: 'success', icon: true },
  expired: { text: 'Invitation expired', tone: 'warning', icon: true },
  revoked: { text: 'Access removed', tone: 'neutral', icon: false },
};

function inviteError(err: unknown): FormError {
  if (err instanceof ApiError) {
    if (err.status === 400) {
      let message = 'Enter a valid email address, like name@example.com.';
      try { message = JSON.parse(err.message)?.message || message; } catch { /* keep the default */ }
      return message.includes('valid email') ? { field: EMAIL, message } : { message };
    }
    if (err.status === 429) return { message: 'Too many invitations in a short time. Try again later.' };
    if (err.status === 403) return { message: 'Your account cannot send invitations.' };
  }
  return { message: 'We could not send the invitation. Try again in a moment.' };
}

export default function CaregiverAccess() {
  const [links, setLinks] = useState<CaregiverLink[] | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [failed, setFailed] = useState(false);
  const [email, setEmail] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState<{ message: string; link?: string } | null>(null);
  const [removing, setRemoving] = useState<CaregiverLink | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removeError, setRemoveError] = useState('');

  const load = useCallback(() => api('/patients/me/caregivers')
    .then(res => { setLinks(res.caregivers || []); setCanManage(!!res.can_manage); setFailed(false); })
    .catch(() => setFailed(true)), []);

  useEffect(() => { load(); }, [load]);

  async function invite(e: FormEvent) {
    e.preventDefault();
    setSent(null);
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
      setErrors([{ field: EMAIL, message: 'Enter a valid email address, like name@example.com.' }]);
      setAttempt(a => a + 1);
      return;
    }
    setBusy(true);
    setErrors([]);
    try {
      const res = await api('/patients/me/caregivers', { method: 'POST', body: JSON.stringify({ email: email.trim() }) });
      setSent({ message: res.message, link: res.invite_link });
      setEmail('');
      load();
    } catch (err) {
      setErrors([inviteError(err)]);
      setAttempt(a => a + 1);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!removing) return;
    setRemoveBusy(true);
    setRemoveError('');
    try {
      await api(`/patients/me/caregivers/${encodeURIComponent(removing.id)}/revoke`, { method: 'POST' });
      setRemoving(null);
      load();
    } catch {
      setRemoveError('We could not remove access. Try again in a moment.');
      setRemoving(null);
    } finally {
      setRemoveBusy(false);
    }
  }

  return (
    <Card title="People who can see my reminders"
      description="A family member or other caregiver you invite sees your upcoming reminders, how often you took your doses, and your approved visits. Nothing else on your record. You can remove access at any time.">
      <Stack gap={4}>
        {failed && <Alert tone="warning">We could not load your caregivers. Try again in a moment.</Alert>}
        {removeError && <Alert tone="danger">{removeError}</Alert>}
        {links === null && !failed && <Skeleton lines={2} height={20} label="Loading caregivers" />}
        {links !== null && links.length === 0 && (
          <EmptyState icon="inbox" title="No caregivers yet." description="Invite someone below." />
        )}
        {links !== null && links.length > 0 && (
          <ul className="ui-list" aria-label="Caregivers">
            {links.map(link => {
              const endedByCaregiver = link.status === 'revoked' && link.revoked_by === 'caregiver';
              const s = endedByCaregiver ? { ...STATUS.revoked, text: 'Ended by the caregiver' }
                : STATUS[link.status] || STATUS.revoked;
              const open = link.status === 'pending' || link.status === 'active';
              return (
                <li key={link.id} className="ui-list__item">
                  <Cluster justify="between" gap={3}>
                    <Stack gap={1}>
                      {/* a long address wraps instead of widening the page at 375 px */}
                      <span style={{ overflowWrap: 'anywhere' }}>{link.email}</span>
                      {/* the date sits outside the badge, which does not wrap, so the row fits at 320 px */}
                      <span><Badge tone={s.tone} icon={s.icon}>{s.text}</Badge>
                        {endedByCaregiver && <> on {formatDate(link.revoked_at)}</>}</span>
                    </Stack>
                    {canManage && open && (
                      <Button variant="secondary" onClick={() => setRemoving(link)}
                        aria-label={`Remove access for ${link.email}`}>Remove access</Button>
                    )}
                  </Cluster>
                </li>
              );
            })}
          </ul>
        )}
        {canManage ? (
          <>
            {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
            {sent && (
              <Alert tone="success">
                {sent.message}
                {sent.link && <> Demo link: <a href={sent.link} data-testid="caregiver-invite-link">open the invitation</a></>}
              </Alert>
            )}
            <form onSubmit={invite} aria-label="Invite a caregiver" noValidate>
              <Field label="Caregiver's email address" error={errorFor(errors, EMAIL)}
                hint="They get a link that works once, for 72 hours.">
                <Input id={EMAIL} type="email" autoComplete="off" value={email} onChange={e => setEmail(e.target.value)} />
              </Field>
              <Button type="submit" variant="primary" loading={busy} loadingText="Sending..." fullWidth>
                Send invitation
              </Button>
            </form>
          </>
        ) : links !== null && (
          <Alert tone="info">This is a shared demo account, so inviting and removing caregivers is turned off.</Alert>
        )}
      </Stack>
      <ConfirmDialog open={!!removing} title="Remove access?"
        message={removing ? (
          <><span style={{ overflowWrap: 'anywhere' }}>{removing.email}</span> will no longer see your reminders, from their
            next visit to the page.</>
        ) : ''}
        confirmLabel="Remove access" onConfirm={remove} onCancel={() => setRemoving(null)} loading={removeBusy} />
    </Card>
  );
}
