'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { AuthShell } from '../../../components/AuthShell';
import { Skeleton } from '../../../components/ui';
import { AcceptInviteForm } from './AcceptForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <AcceptInviteForm token={token} />;
}

// /invite/accept?token=...: the link from a staff invitation email. Nothing is sent until the button is pressed.
export default function AcceptInvitePage() {
  return (
    <AuthShell title="Accept your invitation"
      lead="Choose a password for your PredictiveCare staff account. Your role and care team were set by your administrator."
      note="Demo only: every patient record in PredictiveCare is synthetic, and nothing here is medical advice.">
      <Suspense fallback={<Skeleton height={44} lines={3} label="Loading" />}><FromQuery /></Suspense>
    </AuthShell>
  );
}
