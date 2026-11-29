'use client';
import { useEffect } from 'react';
import { useRouter } from 'next/navigation';
import { PageContainer, PageHeader, Skeleton } from '../../components/ui';
import { homeFor } from '../../lib/roles';
import { loadMe } from '../../lib/session';

// /portal sends each role to its own home, from the role the server reports in GET /auth/me.
export default function PortalIndex() {
  const router = useRouter();
  useEffect(() => {
    if (!localStorage.getItem('token')) { router.replace('/'); return; }
    loadMe().then(me => router.replace(homeFor(me.role))).catch(() => router.replace('/'));
  }, []);
  return (
    <PageContainer>
      <PageHeader title="Opening your home page" />
      <Skeleton label="Loading your home page" lines={3} height={20} />
    </PageContainer>
  );
}
