'use client';
import { useState } from 'react';
import { postPublic } from '../../../lib/publicApi';
import { Alert, Button, ButtonLink, ErrorSummary, errorFor, Field, Input, type FormError } from '../../../components/ui';

const MIN_LENGTH = 12;
const PASSWORD = 'new-password';
const REPEAT = 'repeat-password';

// Opening the emailed link calls nothing: the token is only sent when the person presses the button,
// so a mail scanner that fetches the link cannot use it up.
export function ResetPasswordConfirm({ token }: { token: string }) {
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [done, setDone] = useState('');
  const [busy, setBusy] = useState(false);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (password.length < MIN_LENGTH) { fail({ field: PASSWORD, message: `Use at least ${MIN_LENGTH} characters.` }); return; }
    if (password !== repeat) { fail({ field: REPEAT, message: 'The two passwords do not match.' }); return; }
    setBusy(true);
    setErrors([]);
    try {
      const { status, data } = await postPublic('/auth/password-reset/confirm', { token, new_password: password });
      if (status === 200) setDone(data?.message || 'Your password is updated.');
      else fail({ message: data?.message || 'This reset link is invalid or has expired. Ask for a new one.' });
    } catch {
      fail({ message: 'Could not reach the server. Try again in a moment.' });
    } finally {
      setBusy(false);
    }
  }

  if (!token) {
    return (
      <>
        <Alert tone="danger">This page needs the link from your reset email.</Alert>
        <ButtonLink href="/reset-password" fullWidth>Ask for a new one</ButtonLink>
      </>
    );
  }
  if (done) {
    return (
      <>
        <Alert tone="success">{done}</Alert>
        <ButtonLink href="/" variant="primary" fullWidth>Sign in</ButtonLink>
      </>
    );
  }
  return (
    <>
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={submit} aria-label="Choose a new password" noValidate>
        <Field label="New password" hint={`At least ${MIN_LENGTH} characters.`} error={errorFor(errors, PASSWORD)}>
          <Input id={PASSWORD} type="password" autoComplete="new-password" aria-required="true"
            value={password} onChange={e => setPassword(e.target.value)} />
        </Field>
        <Field label="Repeat the new password" error={errorFor(errors, REPEAT)}>
          <Input id={REPEAT} type="password" autoComplete="new-password" aria-required="true"
            value={repeat} onChange={e => setRepeat(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" fullWidth loading={busy} loadingText="Saving...">
          Set new password
        </Button>
      </form>
    </>
  );
}
