'use client';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { AuthShell } from '../../../components/AuthShell';
import { Skeleton } from '../../../components/ui';
import { AcceptCaregiverForm } from './AcceptForm';

function FromQuery() {
  const token = useSearchParams().get('token') || '';
  return <AcceptCaregiverForm token={token} />;
}

// /caregiver/accept?token=...: the link from a patient's caregiver invitation (FR-3.3.5). Nothing is sent until the
// button is pressed.
export default function AcceptCaregiverPage() {
  return (
    <AuthShell title="Accept a caregiver invitation"
      lead="You will see this person's upcoming reminders, how often they took their doses, and their approved visits. They can remove your access at any time."
      note="Demo only: every patient record in PredictiveCare is synthetic, and nothing here is medical advice.">
      <Suspense fallback={<Skeleton height={44} lines={3} label="Loading" />}><FromQuery /></Suspense>
    </AuthShell>
  );
}
