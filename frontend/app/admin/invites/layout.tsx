import type { Metadata } from 'next';
import type { ReactNode } from 'react';

// A title of its own for this route (rule 30); no patient detail ever goes in a title.
export const metadata: Metadata = { title: 'Staff invitations | PredictiveCare' };

export default function InvitesLayout({ children }: { children: ReactNode }) {
  return children;
}
