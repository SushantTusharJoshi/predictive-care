'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { DeniedPage } from '../../components/RoleDenied';
import { PageContainer, PageHeader } from '../../components/ui';
import { getRole } from '../../lib/api';
import { RxClassify } from './RxClassify';

// Prescription image check for pharmacists and physicians (classify_prescriptions). The server enforces the role;
// other roles get the shared denied state instead of the page.
const RX_ROLES = ['pharmacist', 'physician'];

export default function PrescriptionsPage() {
  const router = useRouter();
  const [ready, setReady] = useState(false);
  const [denied, setDenied] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (!RX_ROLES.includes(getRole())) { setDenied(true); return; }
    setReady(true);
  }, [router]);

  if (denied) return <DeniedPage />;
  return (
    <>
      <Nav />
      <PageContainer width="narrow">
        <PageHeader title="Prescription check"
          description="Upload a synthetic prescription image to read its fields and sort it as valid, needs clarification, unsafe dose or expired. When the reader is unsure or had to read a field twice, the result is marked for a pharmacist's review." />
        {ready && <RxClassify />}
      </PageContainer>
    </>
  );
}
