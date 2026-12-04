'use client';
import { useCallback, useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../../components/Nav';
import { QrCode } from '../../../components/QrCode';
import {
  Alert, Badge, Button, Card, ErrorSummary, errorFor, Field, Input, PageContainer, PageHeader, Skeleton, Stack,
  type FormError,
} from '../../../components/ui';
import { api, ApiError, login as storeSession } from '../../../lib/api';
import { isDemoUsername, type Me } from '../../../lib/roles';
import { loadMe, resetMe } from '../../../lib/session';

type Status = {
  applies: boolean; enrolled: boolean; pending: boolean; key_configured?: boolean; recovery_codes_left?: number;
  enrolment_required?: boolean;
};
type Setup = { secret: string; otpauth_uri: string; enrolment_id: string };

const TITLE = 'Two-factor sign-in';
const PASSWORD = 'enrol-password';
const CODE = 'enrol-code';
const OFF_PASSWORD = 'disable-password';
const OFF_CODE = 'disable-code';
const RESET_USER = 'reset-username';
const RESET_PASSWORD = 'reset-password';
// The server's answer to a wrong password (WRONG_PASSWORD in backend/app/routers/mfa.py), shown under the password
// field; any other 400 on the disable form is about the code.
const WRONG_PASSWORD = 'That password is not right.';

function detailOf(err: unknown): string {
  if (err instanceof ApiError) {
    try {
      const body = JSON.parse(err.message);
      if (typeof body.detail === 'string') return body.detail;
      if (typeof body.message === 'string') return body.message;
    } catch { /* not JSON */ }
  }
  return 'Something went wrong. Nothing was changed. Try again.';
}

// Keep this tab signed in after enrolment or disable: the server ends older sessions of the account and sends a
// new token for this one.
function keepSession(res: any) {
  if (res?.token) {
    storeSession(res.token, res.role, res.name, false);
    resetMe();
  }
}

// Staff accounts turn two-factor sign-in on or off here (backend/app/routers/mfa.py): the password again, a secret
// for the authenticator app, one code to confirm it, then 10 recovery codes shown once. A real admin can also reset
// someone else's. Demo accounts and patients do not use it.
export default function TwoFactorPage() {
  const router = useRouter();
  const [status, setStatus] = useState<Status | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [password, setPassword] = useState('');
  const [setup, setSetup] = useState<Setup | null>(null);
  const [code, setCode] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null);
  const [offPassword, setOffPassword] = useState('');
  const [offCode, setOffCode] = useState('');
  const [resetUser, setResetUser] = useState('');
  const [resetPassword, setResetPassword] = useState('');
  const [resetDone, setResetDone] = useState('');
  const [notice, setNotice] = useState('');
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
    loadMe().then(setMe).catch(() => setMe(null));
  }, [load]);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  // fieldFor400: the field a 400 belongs under, or a function of the server's message that picks it
  async function run(action: () => Promise<void>, fieldFor400?: string | ((message: string) => string)) {
    setErrors([]);
    setNotice('');
    setBusy(true);
    try {
      await action();
    } catch (err) {
      const message = detailOf(err);
      const field = typeof fieldFor400 === 'function' ? fieldFor400(message) : fieldFor400;
      fail(err instanceof ApiError && err.status === 400 && field ? { field, message } : { message });
    } finally {
      setBusy(false);
    }
  }

  function start(e: React.FormEvent) {
    e.preventDefault();
    if (!password) { fail({ field: PASSWORD, message: 'Enter your password.' }); return; }
    run(async () => {
      setSetup(await api('/auth/mfa/enroll/start', { method: 'POST', body: JSON.stringify({ password }) }));
      setPassword('');
    }, PASSWORD);
  }

  function confirm(e: React.FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code.trim())) { fail({ field: CODE, message: 'Enter the 6-digit code from your authenticator app.' }); return; }
    run(async () => {
      const res = await api('/auth/mfa/enroll/confirm', {
        method: 'POST', body: JSON.stringify({ enrolment_id: setup?.enrolment_id, code: code.trim() }),
      });
      keepSession(res);
      setCodes(res.recovery_codes);
      setSetup(null);
      setStatus(s => s && { ...s, enrolled: true, pending: false, enrolment_required: false,
        recovery_codes_left: res.recovery_codes.length });
    }, CODE);
  }

  function disable(e: React.FormEvent) {
    e.preventDefault();
    if (!offPassword) { fail({ field: OFF_PASSWORD, message: 'Enter your password.' }); return; }
    if (!offCode.trim()) { fail({ field: OFF_CODE, message: 'Enter a code from your authenticator app or a recovery code.' }); return; }
    run(async () => {
      const res = await api('/auth/mfa/disable', {
        method: 'POST', body: JSON.stringify({ password: offPassword, code: offCode.trim() }),
      });
      keepSession(res);
      setOffPassword('');
      setOffCode('');
      setCodes(null);
      setStatus(s => s && { ...s, enrolled: false, recovery_codes_left: 0 });
      setNotice('Two-factor sign-in is off. Set it up again to use the staff pages.');
    }, message => (message === WRONG_PASSWORD ? OFF_PASSWORD : OFF_CODE));
  }

  function reset(e: React.FormEvent) {
    e.preventDefault();
    if (!resetUser.trim()) { fail({ field: RESET_USER, message: 'Enter the username to reset.' }); return; }
    if (!resetPassword) { fail({ field: RESET_PASSWORD, message: 'Enter your own password.' }); return; }
    run(async () => {
      const res = await api('/auth/mfa/reset', {
        method: 'POST', body: JSON.stringify({ username: resetUser.trim(), password: resetPassword }),
      });
      setResetDone(`Reset for ${res.username}. They set up two-factor sign-in again at their next sign-in.`);
      setResetUser('');
      setResetPassword('');
    }, RESET_PASSWORD);
  }

  const realAdmin = !!me && me.role === 'admin' && !isDemoUsername(me.username);
  const errorBox = errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />;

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
      <Stack gap={4}>
        <Card title="Status">
          <p><Badge tone="success">On</Badge> You enter a code from your authenticator app after your password.</p>
          <p>Recovery codes left: {status.recovery_codes_left ?? 0}</p>
        </Card>
        <Card title="Turn off two-factor sign-in">
          {errorBox}
          <form onSubmit={disable} aria-label="Turn off two-factor sign-in" noValidate>
            <Field label="Password" error={errorFor(errors, OFF_PASSWORD)}>
              <Input id={OFF_PASSWORD} type="password" autoComplete="current-password" aria-required="true"
                value={offPassword} onChange={e => setOffPassword(e.target.value)} />
            </Field>
            <Field label="Code from the app, or a recovery code" error={errorFor(errors, OFF_CODE)}>
              <Input id={OFF_CODE} autoComplete="one-time-code" aria-required="true"
                value={offCode} onChange={e => setOffCode(e.target.value)} />
            </Field>
            <Button type="submit" loading={busy} loadingText="Turning off...">Turn off</Button>
          </form>
        </Card>
      </Stack>
    );
  } else if (setup) {
    body = (
      <Card title="Add PredictiveCare to your authenticator app">
        <Stack gap={4}>
          <p>Scan this QR code with your authenticator app. Or add an account with the setup key below (time based,
            6 digits, 30 seconds), or open the link on the phone that has the app.</p>
          <QrCode value={setup.otpauth_uri} label="QR code to add PredictiveCare to your authenticator app" />
          <p>Setup key: <code data-testid="mfa-secret">{setup.secret.replace(/(.{4})/g, '$1 ').trim()}</code></p>
          <p><a href={setup.otpauth_uri}>Open in authenticator app</a></p>
          {errorBox}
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
          {status.enrolment_required
            ? <Alert tone="warning" title="Set it up again">An administrator reset your two-factor sign-in. Set it up again now.</Alert>
            : <p><Badge tone="warning">Required</Badge> Staff accounts need two-factor sign-in. Set it up to use the
              staff pages; until then only this page is open.</p>}
          {notice && <p role="status">{notice}</p>}
          {!status.key_configured && <Alert tone="warning" title="Not available yet">
            Two-factor sign-in needs MFA_ENCRYPTION_KEY on the server. Ask your administrator to set it.
          </Alert>}
          {errorBox}
          <form onSubmit={start} aria-label="Set up two-factor sign-in" noValidate>
            <Field label="Your password" hint="Asked again before the setup key is shown." error={errorFor(errors, PASSWORD)}>
              <Input id={PASSWORD} type="password" autoComplete="current-password" aria-required="true"
                value={password} onChange={e => setPassword(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" loading={busy} loadingText="Starting..."
              disabled={!status.key_configured}>Set up two-factor sign-in</Button>
          </form>
        </Stack>
      </Card>
    );
  }

  return (
    <>
      <Nav />
      <PageContainer>
        <PageHeader title={TITLE} description="A code from an authenticator app on your phone, asked for after your password." />
        <Stack gap={6}>
          {body}
          {realAdmin && (
            <Card title="Reset someone's two-factor sign-in"
              description="For a staff member who lost their phone and recovery codes. It turns their two-factor sign-in off, clears a lockout and signs them out; they set it up again at their next sign-in.">
              {resetDone && <p role="status">{resetDone}</p>}
              <form onSubmit={reset} aria-label="Reset two-factor sign-in" noValidate>
                <Field label="Username" error={errorFor(errors, RESET_USER)}>
                  <Input id={RESET_USER} autoComplete="off" aria-required="true"
                    value={resetUser} onChange={e => setResetUser(e.target.value)} />
                </Field>
                <Field label="Your password" hint="Asked again before an account is reset." error={errorFor(errors, RESET_PASSWORD)}>
                  <Input id={RESET_PASSWORD} type="password" autoComplete="current-password" aria-required="true"
                    value={resetPassword} onChange={e => setResetPassword(e.target.value)} />
                </Field>
                <Button type="submit" loading={busy} loadingText="Resetting...">Reset</Button>
              </form>
            </Card>
          )}
        </Stack>
      </PageContainer>
    </>
  );
}
