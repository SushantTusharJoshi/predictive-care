import type { Metadata } from 'next';

// The browser tab names this page (the pages themselves are client components, which cannot export metadata).
export const metadata: Metadata = { title: 'Accept a caregiver invitation | PredictiveCare' };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
