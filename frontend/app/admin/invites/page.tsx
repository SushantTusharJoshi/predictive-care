'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../../components/Nav';
import { PageContainer, PageHeader } from '../../../components/ui';
import { getRole } from '../../../lib/api';
import { StaffInvites } from './StaffInvites';

export default function AdminInvitesPage() {
  const [allowed, setAllowed] = useState(false);
  const router = useRouter();

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (getRole() !== 'admin') { router.push('/dashboard'); return; }
    setAllowed(true);
  }, []);

  if (!allowed) return null;
  return (
    <div>
      <Nav />
      <PageContainer>
        <PageHeader title="Staff invitations"
          description="Invite a physician, nurse, pharmacist or coordinator by email. Each invitation works once, for 48 hours." />
        <StaffInvites />
      </PageContainer>
    </div>
  );
}
