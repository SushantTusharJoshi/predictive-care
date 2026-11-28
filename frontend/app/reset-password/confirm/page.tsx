'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { ResetPasswordConfirm } from './ConfirmForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <ResetPasswordConfirm token={token} />;
}

export default function ResetPasswordConfirmPage() {
  return (
    <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <div className="card" style={{ width: 400 }}>
        <div style={{ fontSize: 24, fontWeight: 700, marginBottom: 4, textAlign: 'center' }}><span style={{ color: 'var(--accent)' }}>Predictive</span>Care</div>
        <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 8 }}>Choose a new password</h1>
        <Suspense fallback={<p>Loading...</p>}><FromQuery /></Suspense>
      </div>
    </main>
  );
}
