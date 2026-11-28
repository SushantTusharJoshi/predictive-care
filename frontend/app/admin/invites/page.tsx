'use client';
import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../../components/Nav';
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
      <div style={{ padding: 24, maxWidth: 1100, margin: '0 auto' }}>
        <h1 style={{ fontSize: 24, fontWeight: 700, marginBottom: 20 }}>Staff invitations</h1>
        <StaffInvites />
      </div>
    </div>
  );
}
