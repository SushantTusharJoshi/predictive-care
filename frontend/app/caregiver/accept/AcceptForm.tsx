'use client';
import { useState } from 'react';
import { postPublic } from '../../../lib/publicApi';
import { Alert, Button, ButtonLink, ErrorSummary, errorFor, Field, Input, type FormError } from '../../../components/ui';

export const MIN_PASSWORD_LEN = 12;
const INVALID = 'This invitation is invalid or has expired. Ask the patient for a new one.';
const PASSWORD = 'caregiver-password';
const REPEAT = 'caregiver-repeat';

// Opening the emailed link calls nothing: the token is only sent when the person presses the button, so a mail
// scanner that fetches the link cannot use the invitation up. A caregiver who already has an account (another
// patient invited them before) enters that account's password; the server says so if it does not match.
export function AcceptCaregiverForm({ token }: { token: string }) {
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [forgot, setForgot] = useState(false);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (password.length < MIN_PASSWORD_LEN) { fail({ field: PASSWORD, message: `Use at least ${MIN_PASSWORD_LEN} characters.` }); return; }
    if (new TextEncoder().encode(password).length > 72) { fail({ field: PASSWORD, message: 'Use at most 72 characters.' }); return; }
    if (password !== repeat) { fail({ field: REPEAT, message: 'The two passwords do not match.' }); return; }
    setBusy(true);
    setErrors([]);
    try {
      const { status, data } = await postPublic('/auth/caregiver-invites/accept', { token, password });
      if (status === 200 && data?.username) setDone(data.username);
      else if (status === 422) fail({ field: PASSWORD, message: data?.message || `Use at least ${MIN_PASSWORD_LEN} characters.` });
      else if (status === 400 && data?.status === 'wrong_password') {
        fail({ field: PASSWORD, message: data.message });
        setForgot(true);
      }
      else if (status === 429) fail({ message: 'Too many attempts. Try again later.' });
      else if (status === 400) fail({ message: data?.message || INVALID });
      else fail({ message: 'Invitations are unavailable right now. Try again later.' });
    } catch {
      fail({ message: 'Could not reach the server. Try again in a moment.' });
    } finally {
      setBusy(false);
    }
  }

  if (!token) {
    return <Alert tone="danger">This page needs the link from your invitation email. Ask the patient for one.</Alert>;
  }
  if (done) {
    return (
      <>
        <Alert tone="success">
          You are linked. Sign in with <span data-testid="caregiver-username">{done}</span> and your password.
        </Alert>
        <ButtonLink href="/" variant="primary" fullWidth>Sign in</ButtonLink>
      </>
    );
  }
  return (
    <>
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={submit} aria-label="Accept caregiver invitation" noValidate>
        <Field label="Password" hint={`At least ${MIN_PASSWORD_LEN} characters. If you already have a caregiver account, enter its password.`}
          error={errorFor(errors, PASSWORD)}>
          <Input id={PASSWORD} type="password" autoComplete="new-password" aria-required="true"
            value={password} onChange={e => setPassword(e.target.value)} />
        </Field>
        <Field label="Repeat the password" error={errorFor(errors, REPEAT)}>
          <Input id={REPEAT} type="password" autoComplete="new-password" aria-required="true"
            value={repeat} onChange={e => setRepeat(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" fullWidth loading={busy} loadingText="Accepting...">
          Accept invitation
        </Button>
      </form>
      {/* a caregiver account resets its password through the same page as patients; the invitation stays usable */}
      {forgot && <p><a href="/reset-password">Forgot your caregiver account password?</a></p>}
    </>
  );
}
