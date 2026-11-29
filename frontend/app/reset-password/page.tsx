'use client';
import { useState } from 'react';
import { postPublic } from '../../lib/publicApi';
import { AuthShell } from '../../components/AuthShell';
import { Button, ErrorSummary, errorFor, Field, Input, type FormError } from '../../components/ui';

const EMAIL = 'reset-email';

// Ask for a reset link. The API answers the same way for every address, so this page does too.
export default function ResetPasswordRequestPage() {
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    // the same address check the browser made before the form turned off its own validation
    if (!email.trim()) { fail({ field: EMAIL, message: 'Enter your email address.' }); return; }
    if (!/^[^\s@]+@[^\s@]+$/.test(email.trim())) { fail({ field: EMAIL, message: 'Enter a valid email address.' }); return; }
    setBusy(true);
    setErrors([]);
    try {
      const { data } = await postPublic('/auth/password-reset/request', { email });
      setMessage(data?.message || 'If an account uses this address, a reset link is on its way.');
    } catch {
      fail({ message: 'Could not reach the server. Try again in a moment.' });
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthShell title="Reset your password"
      lead={message ? undefined : 'Enter the email address you sign in with. We send a link to choose a new password.'}
      links={<a href="/">Back to sign in</a>}>
      {message ? (
        <p role="status">{message}</p>
      ) : (
        <>
          {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
          <form onSubmit={submit} aria-label="Request a password reset" noValidate>
            <Field label="Email address" error={errorFor(errors, EMAIL)}>
              <Input id={EMAIL} name="email" type="email" autoComplete="email" aria-required="true"
                value={email} onChange={e => setEmail(e.target.value)} />
            </Field>
            <Button type="submit" variant="primary" fullWidth loading={busy} loadingText="Sending...">
              Send reset link
            </Button>
          </form>
        </>
      )}
    </AuthShell>
  );
}
