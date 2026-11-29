import type { Metadata } from 'next';

// The browser tab names this page (the pages themselves are client components, which cannot export metadata).
// The same title for every patient: a title never names a patient (rule 41).

export const metadata: Metadata = { title: 'Patient record | PredictiveCare' };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
