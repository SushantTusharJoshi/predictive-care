'use client';
import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { login as doLogin } from '../../lib/api';
import { postPublic } from '../../lib/publicApi';
import { DEMO_ACCOUNTS, homeFor } from '../../lib/roles';
import { resetMe } from '../../lib/session';
import { AuthShell } from '../../components/AuthShell';
import { ErrorSummary } from '../../components/ui';

// The public demo link (owner decision 2026-12-17): opens the app with synthetic data, no form and no click.
// /demo signs in as the demo physician; /demo?as=nurse (any name in DEMO_ACCOUNTS) picks another account.
// POST /auth/demo-login with the name only stores nothing; the banner in components/Nav.tsx says it is a demo.
const DEMO_NAMES = new Set(DEMO_ACCOUNTS.flatMap(a => a.users));
export const DEFAULT_DEMO_ACCOUNT = 'physician';

export function demoAccountFrom(search: string): string {
  const as = new URLSearchParams(search).get('as') || '';
  return DEMO_NAMES.has(as) ? as : DEFAULT_DEMO_ACCOUNT;
}

export default function DemoPage() {
  const router = useRouter();
  const [failed, setFailed] = useState('');
  const started = useRef(false);

  // once per visit, even if React runs the effect twice
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (process.env.NEXT_PUBLIC_DEMO_LOGINS === 'false') { router.replace('/'); return; }
    const username = demoAccountFrom(window.location.search);
    postPublic('/auth/demo-login', { username }).then(({ status, data }) => {
      if (status !== 200 || !data?.token) {
        setFailed(status === 429 ? 'Too many demo sign-ins. Wait a few minutes, then try again.'
          : 'The demo could not open. Try again, or use the demo buttons on the sign-in page.');
        return;
      }
      doLogin(data.token, data.role, data.name, !!data.demo);
      resetMe();
      router.replace(homeFor(data.role));
    }).catch(() => setFailed('The demo could not open. Check your connection and try again.'));
  }, [router]);

  return (
    <AuthShell title="Opening the demo" lead="Synthetic patients, no sign-up"
      links={<a href="/">Go to the sign-in page</a>}>
      {failed
        ? <ErrorSummary errors={[{ message: failed }]} focusKey={1} />
        : <p role="status">Signing you in to the demo with synthetic data...</p>}
    </AuthShell>
  );
}
