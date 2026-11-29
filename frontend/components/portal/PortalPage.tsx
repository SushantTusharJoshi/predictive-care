'use client';
import { useEffect, useState, type ReactNode } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../Nav';
import { DeniedState } from '../RoleDenied';
import { Alert, Card, PageContainer, PageHeader, Skeleton } from '../ui';
import type { Me } from '../../lib/roles';
import { loadMe } from '../../lib/session';

// A role home: the nav, then the page body for the roles listed. Any other role gets the shared denied state
// (what it can use instead and a link to its own home) in place of the page. The server still refuses every call
// the role may not make (403).
export default function PortalPage({ roles, title, children }:
  { roles: string[]; title: string; children: (me: Me) => ReactNode }) {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    loadMe().then(setMe).catch(() => setFailed(true));
  }, []);

  const denied = !!me && !roles.includes(me.role);
  let body: ReactNode;
  if (failed) body = <Notice text="Could not load your account. Sign in again." />;
  else if (!me) body = <Skeleton label="Loading..." lines={3} height={20} />;
  else if (!denied) body = children(me);

  return (
    <div>
      <Nav />
      <PageContainer>
        {denied ? <DeniedState me={me} /> : (
          <>
            <PageHeader title={title} />
            {body}
          </>
        )}
      </PageContainer>
    </div>
  );
}

export function Notice({ text }: { text: string }) {
  return <Alert tone="warning" role="status">{text}</Alert>;
}

export const FORBIDDEN_TEXT = 'This information is not available for your role.';

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return <Card title={title}>{children}</Card>;
}

export function pretty(s: string | null | undefined): string {
  return (s || '').replace(/_/g, ' ');
}
