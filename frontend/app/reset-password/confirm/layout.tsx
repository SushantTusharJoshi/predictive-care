import type { Metadata } from 'next';

// The browser tab names this page (the pages themselves are client components, which cannot export metadata).
export const metadata: Metadata = { title: 'Choose a new password | PredictiveCare' };

export default function Layout({ children }: { children: React.ReactNode }) {
  return children;
}
