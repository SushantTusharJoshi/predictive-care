import type { Metadata } from 'next';
import type { ReactNode } from 'react';

// A title of its own for this route (rule 30); no patient detail ever goes in a title.
export const metadata: Metadata = { title: 'Oversight | PredictiveCare' };

export default function OversightLayout({ children }: { children: ReactNode }) {
  return children;
}
