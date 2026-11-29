'use client';
import { useState } from 'react';
import { Alert, Button, ErrorSummary, errorFor, Field, Input, type FormError } from '../../components/ui';
import { onboardingCall, SignupShell } from './shared';

const EMAIL = 'signup-email';
const INVALID_EMAIL = 'Enter a valid email address.';

// New patient sign-up, step 1: ask for an email. The answer is the same whether or not the address
// already has an account. With EMAIL_PROVIDER=console no mail is sent, so the API returns the link
// and this page shows it (demo mode).
export default function SignupPage() {
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [sent, setSent] = useState<{ message: string; link?: string } | null>(null);

  function fail(error: FormError) {
    setErrors([error]);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const address = email.trim();
    // the same address check the browser made before the form turned off its own validation
    if (!address) { fail({ field: EMAIL, message: 'Enter your email address.' }); return; }
    if (!/^[^\s@]+@[^\s@]+$/.test(address)) { fail({ field: EMAIL, message: INVALID_EMAIL }); return; }
    setLoading(true);
    setErrors([]);
    const { status, body } = await onboardingCall('/start', {
      method: 'POST', body: JSON.stringify({ email: address }),
    });
    setLoading(false);
    if (status === 202) {
      setSent({ message: body.message || 'Check your email for a verification link.', link: body.verification_link });
    } else if (status === 422) {
      fail({ field: EMAIL, message: INVALID_EMAIL });
    } else if (status === 429) {
      fail({ message: 'Too many requests. Try again later.' });
    } else {
      fail({ message: body.message || 'Sign-up is unavailable right now. Try again later.' });
    }
  }

  if (sent) {
    return (
      <SignupShell title="Check your email">
        <p role="status">{sent.message}</p>
        <p className="ui-text-secondary">The link works once and expires in 30 minutes.</p>
        {sent.link && (
          <Alert tone="warning" role={null} title="Demo mode">
            <p>
              This deployment does not send email (EMAIL_PROVIDER=console), so the verification link is shown here.
            </p>
            <a href={sent.link} className="ui-auth__link">Open the verification link</a>
          </Alert>
        )}
      </SignupShell>
    );
  }

  return (
    <SignupShell title="New patient? Sign up" lead="We send a link to your email address to check that it is yours.">
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={submit} aria-label="Sign up" noValidate>
        <Field label="Email address" error={errorFor(errors, EMAIL)}>
          <Input id={EMAIL} name="email" type="email" autoComplete="email" aria-required="true"
            value={email} onChange={e => setEmail(e.target.value)} />
        </Field>
        <Button type="submit" variant="primary" fullWidth loading={loading} loadingText="Sending...">
          Send verification link
        </Button>
      </form>
    </SignupShell>
  );
}
