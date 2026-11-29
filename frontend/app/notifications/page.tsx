'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { api, getRole } from '../../lib/api';
import { DeniedPage } from '../../components/RoleDenied';

type Prefs = { appointment_emails: boolean; dose_emails: boolean };

// Email preferences for the patient role: visit reminders (on by default) and dose reminders (opt-in).
// Other signed-in roles get the shared denied state; without a token it goes to sign-in.
export default function NotificationsPage() {
  const router = useRouter();
  const [role, setRole] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<Prefs | null>(null);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');

  useEffect(() => {
    const r = getRole();
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    setRole(r);
    if (r !== 'patient') return;
    api('/notifications/preferences').then(setPrefs).catch(() => setError('Could not load your email settings.'));
  }, []);

  async function toggle(key: keyof Prefs) {
    if (!prefs) return;
    setError('');
    setSaved('');
    try {
      const next = await api('/notifications/preferences', {
        method: 'PUT', body: JSON.stringify({ [key]: !prefs[key] }),
      });
      setPrefs(next);
      setSaved('Saved.');
    } catch {
      setError('Could not save. Try again.');
    }
  }

  if (role && role !== 'patient') return <DeniedPage />;

  return (
    <>
    <Nav />
    <main id="main" tabIndex={-1} style={{ maxWidth: 560, margin: '40px auto', padding: '0 16px' }}>
      <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 12 }}>Email notifications</h1>
      {role === 'patient' && (
        <section className="card" aria-label="Email preferences">
          {!prefs && !error && <p>Loading...</p>}
          {prefs && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                <input type="checkbox" checked={prefs.appointment_emails} onChange={() => toggle('appointment_emails')} />
                <span>Visit reminders<br />
                  <span style={{ fontSize: 12, color: 'var(--tx3)' }}>One email the day before an approved visit.</span></span>
              </label>
              <label style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
                <input type="checkbox" checked={prefs.dose_emails} onChange={() => toggle('dose_emails')} />
                <span>Dose reminders<br />
                  <span style={{ fontSize: 12, color: 'var(--tx3)' }}>
                    An email at each reminder time with the medication name and dose. Off until you turn it on.
                  </span></span>
              </label>
            </div>
          )}
          {saved && <p role="status" style={{ fontSize: 13, color: 'var(--green)', marginTop: 12 }}>{saved}</p>}
          {error && <p role="alert" style={{ fontSize: 13, color: 'var(--red)', marginTop: 12 }}>{error}</p>}
          <p style={{ fontSize: 12, color: 'var(--tx3)', marginTop: 16 }}>
            Every email also has a link to stop that kind of reminder. PredictiveCare is a synthetic demo.
          </p>
        </section>
      )}
    </main>
    </>
  );
}
