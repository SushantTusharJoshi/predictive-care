'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../components/Nav';
import { getRole } from '../../lib/api';
import { RxClassify } from './RxClassify';

// Prescription image check for pharmacists and physicians (classify_prescriptions). The server enforces the role;
// this redirect only keeps other roles off a page they cannot use.
const RX_ROLES = ['pharmacist', 'physician'];

export default function PrescriptionsPage() {
  const router = useRouter();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    if (!RX_ROLES.includes(getRole())) { router.push('/dashboard'); return; }
    setReady(true);
  }, [router]);

  return (
    <>
      <Nav />
      <main style={{ maxWidth: 820, margin: '0 auto', padding: 24 }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 6 }}>Prescription check</h1>
        <p style={{ fontSize: 13, color: 'var(--tx3)', marginBottom: 16 }}>
          Upload a synthetic prescription image to read its fields and flag it as valid, needs clarification,
          unsafe dose or expired.
        </p>
        {ready && <RxClassify />}
      </main>
    </>
  );
}
