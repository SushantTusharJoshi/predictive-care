'use client';
import { useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import Nav from '../Nav';
import { homeFor, type Me } from '../../lib/roles';
import { loadMe } from '../../lib/session';

// A role home: the nav, then the page body for the roles listed. Any other role gets a short message and a
// link to its own home. The server still refuses every call the role may not make (403).
export default function PortalPage({ roles, title, children }:
  { roles: string[]; title: string; children: (me: Me) => ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    loadMe().then(setMe).catch(() => setFailed(true));
  }, []);

  let body: ReactNode;
  if (failed) body = <Notice text="Could not load your account. Sign in again." />;
  else if (!me) body = <div style={{ color: 'var(--tx3)' }}>Loading...</div>;
  else if (!roles.includes(me.role)) {
    body = (
      <div className="card" role="status">
        This page is not available for your role.{' '}
        <Link href={homeFor(me.role)} style={{ color: 'var(--accent)' }}>Go to your home page</Link>
      </div>
    );
  } else body = children(me);

  return (
    <div>
      <Nav />
      <main style={{ padding: 24, maxWidth: 1200, margin: '0 auto' }}>
        <h1 style={{ fontSize: 24, fontWeight: 700, marginBottom: 20 }}>{title}</h1>
        {body}
      </main>
    </div>
  );
}

export function Notice({ text }: { text: string }) {
  return <div className="card" role="status" style={{ color: 'var(--tx3)' }}>{text}</div>;
}

export const FORBIDDEN_TEXT = 'This information is not available for your role.';

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card" style={{ marginBottom: 16 }}>
      <h2 style={{ fontSize: 16, fontWeight: 600, marginBottom: 12 }}>{title}</h2>
      {children}
    </section>
  );
}

export function pretty(s: string | null | undefined): string {
  return (s || '').replace(/_/g, ' ');
}
