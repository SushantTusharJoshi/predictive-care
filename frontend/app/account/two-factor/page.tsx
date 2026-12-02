'use client';
import { useCallback, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../../components/Nav';
import {
  Alert, Badge, Button, Card, ErrorSummary, errorFor, Field, Input, PageContainer, PageHeader, Skeleton, Stack,
  type FormError,
} from '../../../components/ui';
import { api, ApiError } from '../../../lib/api';

type Status = { applies: boolean; enrolled: boolean; pending: boolean; key_configured: boolean; recovery_codes_left?: number };
type Setup = { secret: string; otpauth_uri: string };

const TITLE = 'Two-factor sign-in';
const CODE = 'enrol-code';

function detailOf(err: unknown): string {
  if (err instanceof ApiError) {
    try { const body = JSON.parse(err.message); if (typeof body.detail === 'string') return body.detail; } catch { /* not JSON */ }
  }
  return 'Something went wrong. Nothing was changed. Try again.';
}

// Staff accounts turn on two-factor sign-in here (backend/app/routers/mfa.py): a secret for the authenticator app,
// one code to confirm it, then 10 recovery codes shown once. Demo accounts and patients do not use it.
export default function TwoFactorPage() {
  const router = useRouter();
  const [status, setStatus] = useState<Status | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [setup, setSetup] = useState<Setup | null>(null);
  const [code, setCode] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null);
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setLoadFailed(false);
    api('/auth/mfa/status').then(setStatus).catch(() => setLoadFailed(true));
  }, []);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    load();
  }, [load]);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function start() {
    setErrors([]);
    setBusy(true);
    try {
      setSetup(await api('/auth/mfa/enroll/start', { method: 'POST' }));
    } catch (err) {
      fail({ message: detailOf(err) });
    } finally {
      setBusy(false);
    }
  }

  async function confirm(e: React.FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code.trim())) { fail({ field: CODE, message: 'Enter the 6-digit code from your authenticator app.' }); return; }
    setErrors([]);
    setBusy(true);
    try {
      const res = await api('/auth/mfa/enroll/confirm', { method: 'POST', body: JSON.stringify({ code: code.trim() }) });
      setCodes(res.recovery_codes);
      setSetup(null);
      setStatus(s => s && { ...s, enrolled: true, pending: false, recovery_codes_left: res.recovery_codes.length });
    } catch (err) {
      fail(err instanceof ApiError && err.status === 400 ? { field: CODE, message: detailOf(err) } : { message: detailOf(err) });
    } finally {
      setBusy(false);
    }
  }

  let body;
  if (loadFailed) {
    body = (
      <Alert tone="danger" title="Your two-factor settings could not be loaded."
        action={<Button icon="refresh" onClick={load}>Try again</Button>}>
        This is a problem on our side. Nothing has been changed.
      </Alert>
    );
  } else if (!status) {
    body = <div role="status"><span className="sr-only">Loading...</span><Skeleton height={48} /></div>;
  } else if (!status.applies) {
    body = <Alert tone="info" title="Not used for this account">
      Two-factor sign-in is for real staff accounts. Demo accounts sign in with the demo email form, and patient accounts use their password.
    </Alert>;
  } else if (codes) {
    body = (
      <Stack gap={4}>
        <Alert tone="success" title="Two-factor sign-in is on">From now on you enter a code from your authenticator app after your password.</Alert>
        <Card title="Your recovery codes">
          <p>Each code works once, if you lose your phone. Save them somewhere safe now: they are not shown again.</p>
          <ul aria-label="Recovery codes">
            {codes.map(c => <li key={c}><code>{c}</code></li>)}
          </ul>
        </Card>
      </Stack>
    );
  } else if (status.enrolled) {
    body = (
      <Card title="Status">
        <p><Badge tone="success">On</Badge> You enter a code from your authenticator app after your password.</p>
        <p>Recovery codes left: {status.recovery_codes_left ?? 0}</p>
      </Card>
    );
  } else if (setup) {
    body = (
      <Card title="Add PredictiveCare to your authenticator app">
        <Stack gap={4}>
          <p>In your authenticator app, add an account with this setup key (time based, 6 digits, 30 seconds),
            or open the link on the phone that has the app.</p>
          <p>Setup key: <code data-testid="mfa-secret">{setup.secret.replace(/(.{4})/g, '$1 ').trim()}</code></p>
          <p><a href={setup.otpauth_uri}>Open in authenticator app</a></p>
          {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
          <form onSubmit={confirm} aria-label="Confirm two-factor sign-in" noValidate>
            <Field label="Code from the app" error={errorFor(errors, CODE)}>
              <Input id={CODE} name="code" inputMode="numeric" autoComplete="one-time-code" aria-required="true"
                value={code} onChange={e => setCode(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" loading={busy} loadingText="Checking...">Turn on</Button>
          </form>
        </Stack>
      </Card>
    );
  } else {
    body = (
      <Card title="Status">
        <Stack gap={4}>
          <p><Badge tone="warning">Off</Badge> Only your password protects this account.</p>
          {!status.key_configured && <Alert tone="warning" title="Not available yet">
            Two-factor sign-in needs MFA_ENCRYPTION_KEY on the server. Ask your administrator to set it.
          </Alert>}
          {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
          <div><Button variant="primary" onClick={start} loading={busy} loadingText="Starting..."
            disabled={!status.key_configured}>Set up two-factor sign-in</Button></div>
        </Stack>
      </Card>
    );
  }

  return (
    <>
      <Nav />
      <PageContainer>
        <PageHeader title={TITLE} description="A code from an authenticator app on your phone, asked for after your password." />
        {body}
      </PageContainer>
    </>
  );
}
