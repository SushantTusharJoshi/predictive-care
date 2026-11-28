'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { UnsubscribeForm } from './UnsubscribeForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <UnsubscribeForm token={token} />;
}

export default function UnsubscribePage() {
  return (
    <main style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
      <div className="card" style={{ width: 400 }}>
        <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 8 }}>Email reminders</h1>
        <Suspense fallback={<p>Loading...</p>}><FromQuery /></Suspense>
      </div>
    </main>
  );
}
