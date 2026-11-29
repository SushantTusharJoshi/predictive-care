'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { AuthShell } from '../../../components/AuthShell';
import { Skeleton } from '../../../components/ui';
import { ResetPasswordConfirm } from './ConfirmForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <ResetPasswordConfirm token={token} />;
}

export default function ResetPasswordConfirmPage() {
  return (
    <AuthShell title="Choose a new password" links={<a href="/">Back to sign in</a>}>
      <Suspense fallback={<Skeleton height={44} lines={3} label="Loading" />}><FromQuery /></Suspense>
    </AuthShell>
  );
}
