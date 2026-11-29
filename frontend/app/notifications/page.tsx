'use client';
import { useCallback, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { DeniedState } from '../../components/RoleDenied';
import { Alert, Badge, Button, Card, Checkbox, PageContainer, PageHeader, Skeleton, Stack } from '../../components/ui';
import { api, getRole } from '../../lib/api';
import type { Me } from '../../lib/roles';
import { loadMe } from '../../lib/session';

type Prefs = { appointment_emails: boolean; dose_emails: boolean };

const TITLE = 'Email reminders';

// Email preferences for the patient role: visit reminders (on by default) and dose reminders (opt-in).
// Other signed-in roles get the shared denied state; without a token it goes to sign-in.
export default function NotificationsPage() {
  const router = useRouter();
  const [role, setRole] = useState<string | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  const [saving, setSaving] = useState<keyof Prefs | null>(null);

  const load = useCallback(() => {
    setLoadFailed(false);
    api('/notifications/preferences').then(setPrefs).catch(() => setLoadFailed(true));
  }, []);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    const r = getRole();
    setRole(r);
    if (r && r !== 'patient') loadMe().then(setMe).catch(() => setMe(null));
    if (r !== 'patient') return;
    load();
  }, [load]);

  async function toggle(key: keyof Prefs) {
    if (!prefs) return;
    setError('');
    setSaved('');
    setSaving(key);
    try {
      const next = await api('/notifications/preferences', {
        method: 'PUT', body: JSON.stringify({ [key]: !prefs[key] }),
      });
      setPrefs(next);
      setSaved('Saved.');
    } catch {
      setError('Could not save. Your choice was not changed. Try again.');
    }
    setSaving(null);
  }

  let body;
  if (role === null) body = null;
  else if (role !== 'patient') body = <DeniedState me={me} role={role} />;
  else {
    body = (
      <>
        <PageHeader title={TITLE} description="Choose which emails we send you. You can change this at any time." />
        <Card title="Email preferences">
          {loadFailed ? (
            <Alert tone="danger" title="Your email settings could not be loaded."
              action={<Button icon="refresh" onClick={load}>Try again</Button>}>
              This is a problem on our side. Nothing has been changed.
            </Alert>
          ) : !prefs ? (
            <div role="status">
              <span className="sr-only">Loading your email settings...</span>
              <Stack gap={4}>
                <Skeleton height={48} />
                <Skeleton height={48} />
              </Stack>
            </div>
          ) : (
            <Stack gap={2}>
              <Checkbox label="Visit reminders" checked={prefs.appointment_emails}
                hint="One email the day before an approved visit."
                aria-busy={saving === 'appointment_emails' || undefined}
                onChange={() => toggle('appointment_emails')} />
              <Checkbox label="Dose reminders" checked={prefs.dose_emails}
                hint="An email at each reminder time with the medicine name and dose. Off until you turn it on."
                aria-busy={saving === 'dose_emails' || undefined}
                onChange={() => toggle('dose_emails')} />
            </Stack>
          )}
          {saved && (
            <p role="status" className="ui-prefs__status"><Badge tone="success">{saved}</Badge></p>
          )}
          {error && <Alert tone="danger" className="ui-prefs__status">{error}</Alert>}
          <p className="ui-prefs__note">
            Every email also has a link to stop that kind of reminder. PredictiveCare is a synthetic demo.
          </p>
        </Card>
      </>
    );
  }

  return (
    <div>
      <Nav />
      <PageContainer width="narrow" className={role === 'patient' ? 'ui-patient' : undefined}>
        {body}
      </PageContainer>
    </div>
  );
}
