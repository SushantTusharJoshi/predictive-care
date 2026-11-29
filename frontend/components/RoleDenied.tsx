'use client';
import { useEffect, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import Nav from './Nav';
import { ButtonLink, Card, Icon, PageContainer, PageHeader, Stack } from './ui';
import { getRole } from '../lib/api';
import { canOpen, homeFor, navItems, roleLabel, type Me } from '../lib/roles';
import { loadMe } from '../lib/session';

export const DENIED_TITLE = 'Not available for your role';
export const DENIED_TEXT = 'This page is not available for your role.';

export type Alternative = { href: string; label: string };

// The shared "not available for your role" state, shown when a signed-in role opens a page it cannot use. It is a
// page of its own (the page's h1), never blank and never a 404: it names the role, lists what the role can use
// instead and links back home. It renders no data from the page that was refused; the server still answers 403.
export function DeniedState({ me, role, alternative }: { me?: Me | null; role?: string; alternative?: Alternative }) {
  const path = usePathname();
  const r = me?.role || role || '';
  // the role's own pages, without the one it was just refused
  const others = navItems(me ?? null).filter(i => i.href !== alternative?.href && i.href.split('?')[0] !== path);
  const home = r ? homeFor(r) : '/';
  return (
    <div data-testid="role-denied">
      <PageHeader title={DENIED_TITLE}
        description={<>{DENIED_TEXT} You are signed in as {r ? roleLabel(r) : 'a role without access'}.</>} />
      <Card title="What you can do instead">
        <Stack gap={4}>
          {alternative && (
            <p>
              <Link href={alternative.href} className="ui-denied__primary">{alternative.label}</Link>
            </p>
          )}
          {others.length > 0 && (
            <ul className="ui-denied__links">
              {others.map(i => (
                <li key={i.href}>
                  <Link href={i.href} className="ui-denied__link">
                    {i.label}
                    <Icon name="chevron-right" size={18} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <div>
            <ButtonLink href={home} variant="primary" icon="arrow-left">Go to your home page</ButtonLink>
          </div>
        </Stack>
      </Card>
    </div>
  );
}

// A whole page in the denied state, for screens that check the role before loading anything. The account comes
// from GET /auth/me (shared with the nav), so the list of other pages matches the nav.
export function DeniedPage({ alternative }: { alternative?: Alternative }) {
  const [me, setMe] = useState<Me | null>(null);
  const [role, setRole] = useState('');

  useEffect(() => {
    setRole(getRole());
    loadMe().then(setMe).catch(() => setMe(null));
  }, []);

  return (
    <div>
      <Nav />
      <PageContainer>
        <DeniedState me={me} role={role} alternative={alternative} />
      </PageContainer>
    </div>
  );
}

// Wraps a page that has no role check of its own (rules in ROUTE_ACCESS, lib/roles.ts). The page mounts, and so
// fetches, only once GET /auth/me shows the role may use it; any other role gets DeniedPage. Without a token the
// page mounts as before and sends the visitor to sign-in itself (or the API's 401 does); if the account cannot be
// read, the server still answers 403.
export function RoleGate({ route, children }: { route: string; children: ReactNode }) {
  const [state, setState] = useState<'loading' | 'allowed' | 'denied'>('loading');

  useEffect(() => {
    // Signed out: straight to sign-in, before the page asks the API for anything (owner decision, 2026-11-29)
    if (!localStorage.getItem('token')) { window.location.replace('/'); return; }
    loadMe()
      .then(me => setState(canOpen(me, route) ? 'allowed' : 'denied'))
      .catch(() => setState('allowed'));
  }, [route]);

  if (state === 'allowed') return <>{children}</>;
  if (state === 'denied') return <DeniedPage />;
  return <div><Nav /></div>;
}
