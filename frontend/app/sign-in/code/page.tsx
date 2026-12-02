'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { login as doLogin } from '../../../lib/api';
import { clearChallenge, readChallenge } from '../../../lib/mfa';
import { postPublic } from '../../../lib/publicApi';
import { homeFor } from '../../../lib/roles';
import { resetMe } from '../../../lib/session';
import { AuthShell } from '../../../components/AuthShell';
import { Button, ErrorSummary, errorFor, Field, Input, type FormError } from '../../../components/ui';

const CODE = 'mfa-code';

// The second sign-in step for a staff account with two-factor on: a 6-digit code from the authenticator app, or
// one of the recovery codes. The password step (the sign-in page) left a 5-minute challenge in this tab.
export default function SignInCodePage() {
  const router = useRouter();
  const [challenge, setChallenge] = useState<string | null>(null);
  const [code, setCode] = useState('');
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [busy, setBusy] = useState(false);

  useEffect(() => { setChallenge(readChallenge()); }, []);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!code.trim()) { fail({ field: CODE, message: 'Enter the code from your authenticator app.' }); return; }
    setBusy(true);
    setErrors([]);
    try {
      const { status, data } = await postPublic('/auth/mfa/verify', { mfa_token: challenge, code: code.trim() });
      if (status === 200 && data?.token) {
        clearChallenge();
        doLogin(data.token, data.role, data.name, !!data.demo);
        resetMe();
        router.push(homeFor(data.role));
        return;
      }
      const detail = typeof data?.detail === 'string' ? data.detail : '';
      if (status === 429) {
        // the server says whether it is the 5-minute limit or the 24-hour lock
        const locked = typeof data?.message === 'string' && data.message.includes('24 hours');
        fail({ message: locked ? data.message : 'Too many wrong codes. Wait 5 minutes, then try again.' });
      } else if (status === 401 && detail.startsWith('Your sign-in has expired')) {
        clearChallenge();
        setChallenge('');
      } else if (status === 401) fail({ field: CODE, message: detail || 'That code is not right. Try again.' });
      else if (status === 422) fail({ field: CODE, message: 'Enter the 6-digit code, or a recovery code like ABCD-EFGH-IJKL-MNOP.' });
      else fail({ message: detail || 'Sign-in failed. Try again in a moment.' });
    } catch {
      fail({ message: 'Could not reach the server. Try again in a moment.' });
    } finally {
      setBusy(false);
    }
  }

  if (challenge === null) return null;
  if (!challenge) {
    return (
      <AuthShell title="Sign in again" links={<a href="/">Back to sign in</a>}>
        <p role="status">Your sign-in has expired or was started in another tab. Sign in with your password again.</p>
      </AuthShell>
    );
  }
  return (
    <AuthShell title="Enter your sign-in code"
      lead="Open your authenticator app and enter the 6-digit code for PredictiveCare. Lost your phone? Enter one of your recovery codes instead."
      links={<a href="/" onClick={clearChallenge}>Back to sign in</a>}>
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={submit} aria-label="Sign-in code" noValidate>
        <Field label="Code" hint="6 digits, or a recovery code like ABCD-EFGH-IJKL-MNOP" error={errorFor(errors, CODE)}>
          <Input id={CODE} name="code" autoComplete="one-time-code" aria-required="true" autoFocus
            value={code} onChange={e => setCode(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" fullWidth loading={busy} loadingText="Checking...">
          Verify
        </Button>
      </form>
    </AuthShell>
  );
}
