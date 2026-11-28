'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { AcceptInviteForm } from './AcceptForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <AcceptInviteForm token={token} />;
}

// /invite/accept?token=...: the link from a staff invitation email. Nothing is sent until the button is pressed.
export default function AcceptInvitePage() {
  return (
    <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 16 }}>
      <div className="card" style={{ width: '100%', maxWidth: 420 }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 8 }}>Accept your invitation</h1>
        <p style={{ fontSize: 13, color: 'var(--tx3)', marginBottom: 16 }}>
          Choose a password for your PredictiveCare staff account. Your role and care team were set by your administrator.
        </p>
        <Suspense fallback={<p>Loading...</p>}><FromQuery /></Suspense>
        <p style={{ fontSize: 12, color: 'var(--tx3)', marginTop: 20, lineHeight: 1.5 }}>
          Demo only: every patient record in PredictiveCare is synthetic, and nothing here is medical advice.
        </p>
      </div>
    </main>
  );
}
