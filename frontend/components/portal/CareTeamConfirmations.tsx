'use client';
import { useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import type { Me } from '../../lib/roles';
import { Alert, Button, Card, Cluster, ConfirmDialog, Stack } from '../ui';

// Security review L-9: an admin invite that copies another staff member's care team (same_team_as) grants none of
// those patients until a physician on each patient's care team confirms. This panel lists the requests that
// touch the physician's own patients. Only physicians load it; with nothing waiting it renders nothing.
export type TeamRequest = {
  invite_id: string; staff: string; role: string; same_team_as: string; invited_by: string;
  created_at: string; mrns: string[]; patient_count: number;
};
type Pending = { request: TeamRequest; confirm: boolean };

const day = (s: string) => String(s).slice(0, 10);

export default function CareTeamConfirmations({ me }: { me: Me }) {
  const [requests, setRequests] = useState<TeamRequest[] | null>(null);
  const [canDecide, setCanDecide] = useState(false);
  const [failed, setFailed] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState('');
  const [error, setError] = useState('');
  const isPhysician = me.role === 'physician';

  async function load() {
    try {
      const res = await api('/staff/care-team-requests');
      setRequests(res.requests || []);
      setCanDecide(res.can_decide === true);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }

  useEffect(() => { if (isPhysician) load(); }, [isPhysician]);

  async function decide() {
    if (!pending) return;
    const { request, confirm } = pending;
    setBusy(true);
    setError('');
    try {
      await api(`/staff/care-team-requests/${encodeURIComponent(request.invite_id)}/${confirm ? 'confirm' : 'decline'}`,
        { method: 'POST' });
      setDone(confirm
        ? `${request.staff} can now see ${request.patient_count} of your patients.`
        : `${request.staff} will not see these ${request.patient_count} patients.`);
      setRequests(list => (list || []).filter(r => r.invite_id !== request.invite_id));
    } catch (err) {
      if (isForbidden(err)) setCanDecide(false);
      setError(isForbidden(err)
        ? 'Confirming care-team requests is turned off for this account. Nothing was changed.'
        : 'Nothing was changed. The request may have been decided already; reload the page to check.');
    } finally {
      setBusy(false);
      setPending(null);
    }
  }

  if (!isPhysician) return null;
  if (failed) {
    return (
      <Alert tone="warning" title="Care team confirmations could not be loaded"
        action={<Button icon="refresh" onClick={load}>Try again</Button>}>
        Staff waiting to join your care team are listed here when the service is back.
      </Alert>
    );
  }
  if (!requests || (requests.length === 0 && !done && !error)) return null;

  return (
    <Card title="Care team confirmations"
      description="An administrator invited these staff onto a care team you share. They see these patients only after a physician on the team confirms.">
      <Stack gap={4}>
        {done && <Alert tone="success" title={done} />}
        {error && <Alert tone="danger" title={`Error: ${error}`} />}
        {!canDecide && requests.length > 0 && (
          <Alert tone="info" role={null} title="Confirming is turned off for demo accounts">
            A physician signed in with their own account confirms or declines these requests.
          </Alert>
        )}
        {requests.length === 0 ? (
          <p className="ui-text-secondary">Nothing else is waiting for your decision.</p>
        ) : (
          <ul className="ui-list" aria-label="Care team requests">
            {requests.map(r => (
              <li key={r.invite_id} className="ui-list__item">
                <Stack gap={3}>
                  <div>
                    <p><strong>{r.staff}</strong> <span className="ui-capitalize">({r.role})</span> would join the care team of {r.same_team_as} for {r.patient_count} of your patients.</p>
                    <p className="ui-text-secondary ui-text-sm">
                      MRN {r.mrns.join(', ')}. Invited by {r.invited_by} on <span className="ui-tabular">{day(r.created_at)}</span>.
                    </p>
                  </div>
                  {canDecide && (
                    <Cluster gap={2}>
                      <Button variant="primary" icon="check" onClick={() => setPending({ request: r, confirm: true })}
                        aria-label={`Confirm access for ${r.staff}`}>Confirm</Button>
                      <Button icon="x" onClick={() => setPending({ request: r, confirm: false })}
                        aria-label={`Decline access for ${r.staff}`}>Decline</Button>
                    </Cluster>
                  )}
                </Stack>
              </li>
            ))}
          </ul>
        )}
      </Stack>
      <ConfirmDialog open={!!pending} tone={pending?.confirm ? 'primary' : 'danger'}
        title={pending?.confirm ? `Give ${pending.request.staff} access?` : `Decline access for ${pending?.request.staff ?? ''}?`}
        message={pending
          ? pending.confirm
            ? `${pending.request.staff} will see the records of ${pending.request.patient_count} patients on your care team (MRN ${pending.request.mrns.join(', ')}). This is recorded in the audit log.`
            : `${pending.request.staff} will not get these ${pending.request.patient_count} patients from this invitation. This is recorded in the audit log and cannot be undone here.`
          : ''}
        confirmLabel={pending?.confirm ? 'Confirm access' : 'Decline access'} loading={busy}
        onConfirm={decide} onCancel={() => setPending(null)} />
    </Card>
  );
}
